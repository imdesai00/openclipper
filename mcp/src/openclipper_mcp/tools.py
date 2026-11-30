"""The tools. Each is a thin call to the REST API (SPEC §5: one service layer, no logic duplicated here) plus the shaping of
its answer into a small typed result. Where a tool has to make a choice for Claude, the docstring says so."""

from __future__ import annotations

from collections.abc import Callable
from typing import Annotated, Any, Literal

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from openclipper_mcp import models as m
from openclipper_mcp.client import ApiError, Rest
from openclipper_mcp.config import Config

TokenOf = Callable[[Context], str]
Id = Annotated[str, Field(min_length=36, max_length=36, description="An id exactly as returned by another tool.")]
Limit = Annotated[int, Field(ge=1, le=100, description="How many to return (1 to 100).")]
INSTRUCTIONS = """OpenClipper turns long videos into short clips. A normal run: create_project, add_video_source (or have the person
upload in the app), wait until get_source_status says ready, start_video_analysis (transcript), find_highlights, get_highlights,
create_clip, edit_clip / generate_captions, generate_metadata, render_clip, then get_clip for the download link. Every slow step
returns a job: poll get_job_status. Never claim a video was published: nothing is published by this server. delete_project is
two steps: show the person the summary and only repeat the call with the confirmation_token if they agree."""


def _s(v: Any) -> str:
    return "" if v is None else str(v)


def build(server: MCPServer, rest: Rest, cfg: Config, token_of: TokenOf) -> None:
    async def call(ctx: Context, tool: str, method: str, path: str, **kw: Any) -> Any:
        try:
            return await rest.call(method, path, token_of(ctx), tool=tool, **kw)
        except ApiError as exc:
            raise ToolError(str(exc)) from None  # the model sees the reason, never a traceback

    def link(path: str) -> str:
        return f"{cfg.links_base}{path}"

    def job(j: dict[str, Any] | None) -> m.Job | None:
        return None if not j else m.Job.model_validate({**j, "id": _s(j["id"])})

    def render(r: dict[str, Any]) -> m.Render:
        url = r.get("download_url")
        problems = [
            c["message"] for c in (r.get("qc_report") or {}).get("checks", []) if c.get("severity") in ("warn", "fail")
        ]
        return m.Render.model_validate(
            {**r, "id": _s(r["id"]), "qc_problems": problems, "download_url": link(url) if url else None}
        )

    def clip(c: dict[str, Any]) -> m.Clip:
        v = c["version"]
        return m.Clip(
            id=_s(c["id"]), source_id=_s(c["source_id"]), title=c["title"], version=c["current_version"],
            start_ms=v["start_ms"], end_ms=v["end_ms"], aspect=v["aspect"],
            captions={"template": c.get("template_name")},
            renders=[render(r) for r in c.get("renders", [])], link=link(f"/clips/{c['id']}"),
        )  # fmt: skip

    # ------------------------------------------------------------------------------------------ projects
    @server.tool()
    async def list_projects(ctx: Context, cursor: str | None = None, limit: Limit = 20) -> m.Page[m.Project]:
        """List the projects you can see, newest first. Use `cursor` from a previous answer to get the next page."""
        r = await call(ctx, "list_projects", "GET", "/projects", params={"cursor": cursor, "limit": limit})
        items = [
            m.Project.model_validate({**p, "id": _s(p["id"]), "link": link(f"/projects/{p['id']}")}) for p in r["items"]
        ]
        return m.Page[m.Project](items=items, next_cursor=r.get("next_cursor"))

    @server.tool()
    async def create_project(
        ctx: Context,
        name: Annotated[str, Field(min_length=1, max_length=200)],
        description: Annotated[str | None, Field(max_length=2000)] = None,
    ) -> m.Project:
        """Create a project, the folder that holds videos and their clips."""
        p = await call(ctx, "create_project", "POST", "/projects", json={"name": name, "description": description})
        return m.Project.model_validate({**p, "id": _s(p["id"]), "link": link(f"/projects/{p['id']}")})

    @server.tool()
    async def delete_project(
        ctx: Context, project_id: Id, confirmation_token: Annotated[str | None, Field(max_length=200)] = None
    ) -> m.Confirmation | m.Deleted:
        """Permanently delete a project and everything in it. TWO STEPS. Call without `confirmation_token` first: nothing is
        deleted, you get a summary. Show it to the person. Only if they clearly agree, call again with the token."""
        if not confirmation_token:
            c = await call(ctx, "delete_project", "POST", "/confirmations",
                           json={"action": "delete_project", "target_id": project_id})  # fmt: skip
            return m.Confirmation(
                summary=c["summary"],
                confirmation_token=c["confirmation_token"],
                expires_at=c["expires_at"],
                next_step="Ask the person to confirm. If they do, call delete_project again with this confirmation_token.",
            )
        p = await call(ctx, "delete_project", "GET", f"/projects/{project_id}")
        await call(ctx, "delete_project", "DELETE", f"/projects/{project_id}",
                   json={"confirm_name": p["name"]}, headers={"X-Confirmation-Token": confirmation_token})  # fmt: skip
        return m.Deleted(message=f'Deleted the project "{p["name"]}" and everything in it.')

    # ------------------------------------------------------------------------------------------ videos
    @server.tool()
    async def add_video_source(
        ctx: Context,
        project_id: Id,
        url: Annotated[str | None, Field(max_length=2000, description="A direct video link or a YouTube link.")] = None,
        i_have_the_right_to_use_this_video: Annotated[
            bool, Field(description="Must be true, and only if the person has told you they own it or have permission.")
        ] = False,
    ) -> m.Source:
        """Add a video from a link. Large files cannot be sent through this server: without a `url`, or for a file on the
        person's computer, send them to the project page (the `link` in the answer) to upload it there."""
        if not url:
            raise ToolError(
                f"To upload a file, open {link(f'/projects/{project_id}')} and add it there. This tool takes a link."
            )
        if not i_have_the_right_to_use_this_video:
            raise ToolError(
                "Ask the person whether they own this video or have permission to use it. Only then set the flag to true."
            )
        s = await call(ctx, "add_video_source", "POST", f"/projects/{project_id}/sources/link",
                       json={"url": url, "attested": True})  # fmt: skip
        return _source(s, "Queued. Poll get_source_status until it is ready.")

    def _source(s: dict[str, Any], note: str | None = None) -> m.Source:
        return m.Source.model_validate(
            {
                **s,
                "id": _s(s["id"]),
                "project_id": _s(s["project_id"]),
                "link": link(f"/sources/{s['id']}"),
                "note": note,
            }
        )

    @server.tool()
    async def list_sources(
        ctx: Context, project_id: Id, cursor: str | None = None, limit: Limit = 20
    ) -> m.Page[m.Source]:
        """List the videos in a project."""
        r = await call(
            ctx, "list_sources", "GET", f"/projects/{project_id}/sources", params={"cursor": cursor, "limit": limit}
        )
        return m.Page[m.Source](items=[_source(s) for s in r["items"]], next_cursor=r.get("next_cursor"))

    @server.tool()
    async def get_source_status(ctx: Context, source_id: Id) -> m.Source:
        """Is the video ready? `status` is pending, processing, ready or failed (with `error_message`)."""
        return _source(await call(ctx, "get_source_status", "GET", f"/sources/{source_id}"))

    @server.tool()
    async def start_video_analysis(
        ctx: Context,
        source_id: Id,
        language: Annotated[
            str | None, Field(max_length=10, description="Spoken language code like 'en'; omit to detect it.")
        ] = None,
        force: Annotated[
            bool, Field(description="Transcribe again even though a transcript exists (adds a new version).")
        ] = False,
    ) -> m.Started:
        """Transcribe the video (speech recognition on this machine). Needed before highlights and captions. A transcript
        that already exists is kept and nothing is started, unless you pass force: a person may have edited it."""
        if not force:
            try:
                await call(ctx, "start_video_analysis", "GET", f"/sources/{source_id}/transcript", params={"limit": 1})
                return m.Started(reused=True, message="This video already has a transcript, so nothing was started.")
            except ToolError:
                pass  # no transcript yet (or not readable): go on and let the start request give the real reason
        r = await call(ctx, "start_video_analysis", "POST", f"/sources/{source_id}/transcribe",
                       json={"language": language, "force": force})  # fmt: skip
        if r["reused"]:
            return m.Started(reused=True, message="An identical transcript already exists, so nothing was started.")
        return m.Started(reused=False, message="Transcription started. Poll get_job_status.", job=job(r["job"]))

    @server.tool()
    async def get_transcript(
        ctx: Context,
        source_id: Id,
        offset: Annotated[int, Field(ge=0)] = 0,
        limit: Annotated[int, Field(ge=1, le=300)] = 100,
    ) -> m.Transcript:
        """Read the transcript in parts (a long one does not fit in one answer). Times are in milliseconds."""
        r = await call(
            ctx, "get_transcript", "GET", f"/sources/{source_id}/transcript", params={"offset": offset, "limit": limit}
        )
        t, segs = r["transcript"], r["segments"]
        total = t["segment_count"]
        nxt = offset + len(segs)
        return m.Transcript(
            source_id=_s(t["source_id"]), version=t["version"], language=t.get("language"), total_segments=total,
            returned=len(segs), next_offset=nxt if nxt < total else None,
            segments=[m.Segment(index=x["idx"], start_ms=x["start_ms"], end_ms=x["end_ms"], text=x["text"]) for x in segs],
        )  # fmt: skip

    # ------------------------------------------------------------------------------------------ highlights and clips
    @server.tool()
    async def find_highlights(
        ctx: Context,
        source_id: Id,
        what_to_look_for: Annotated[str | None, Field(max_length=1000)] = None,
        min_seconds: Annotated[int | None, Field(ge=5, le=600)] = None,
        max_seconds: Annotated[int | None, Field(ge=5, le=600)] = None,
    ) -> m.Started:
        """Ask the AI model to suggest clips from the transcript. It only points at what was said; the times and text come
        from the real transcript. Then call get_highlights. An identical earlier request is reused."""
        body = {"prompt": what_to_look_for, "min_seconds": min_seconds, "max_seconds": max_seconds}
        r = await call(ctx, "find_highlights", "POST", f"/sources/{source_id}/highlights",
                       json={k: v for k, v in body.items() if v is not None})  # fmt: skip
        if r["reused"]:
            return m.Started(reused=True, message="The same request was answered before. Call get_highlights.")
        return m.Started(
            reused=False, message="Started. Poll get_job_status, then call get_highlights.", job=job(r["job"])
        )

    @server.tool()
    async def get_highlights(ctx: Context, source_id: Id) -> m.Highlights:
        """The suggested clips from the latest run, best first. `score` is an AI relevance score, not a prediction of views."""
        runs = await call(ctx, "get_highlights", "GET", f"/sources/{source_id}/highlights")
        if not runs:
            return m.Highlights(source_id=source_id, message="No highlights yet. Call find_highlights first.")
        rid = runs[0]["id"]
        r = await call(ctx, "get_highlights", "GET", f"/sources/{source_id}/highlights/{rid}")
        cands = [m.Highlight(id=_s(c["id"]), rank=c["rank"], start_ms=c["start_ms"], end_ms=c["end_ms"], title=c["title"],
                             hook=c.get("hook"), text=c.get("text"), score=c["final_score"], status=c["status"])
                 for c in r["candidates"]]  # fmt: skip
        return m.Highlights(source_id=source_id, run_id=_s(rid), candidates=cands,
                            message="" if cands else "The run found no clips.")  # fmt: skip

    @server.tool()
    async def create_clip(
        ctx: Context,
        source_id: Id,
        highlight_id: Annotated[
            str | None, Field(description="Make the clip from this suggestion (from get_highlights).")
        ] = None,
        start_ms: Annotated[int | None, Field(ge=0)] = None,
        end_ms: Annotated[int | None, Field(gt=0)] = None,
        title: Annotated[str | None, Field(max_length=200)] = None,
    ) -> m.Clip:
        """Make a clip, either from a highlight or from a start and end time in milliseconds. Asking twice for the same
        highlight returns the same clip."""
        if highlight_id:
            c = await call(ctx, "create_clip", "POST", f"/highlights/{highlight_id}/clip")
        else:
            if start_ms is None or end_ms is None:
                raise ToolError("Give either highlight_id, or both start_ms and end_ms.")
            c = await call(ctx, "create_clip", "POST", f"/sources/{source_id}/clips",
                           json={"start_ms": start_ms, "end_ms": end_ms, "title": title})  # fmt: skip
        return clip(c)

    @server.tool()
    async def list_clips(ctx: Context, source_id: Id) -> list[m.ClipSummary]:
        """The clips made from a video."""
        r = await call(ctx, "list_clips", "GET", f"/sources/{source_id}/clips")
        return [m.ClipSummary(id=_s(c["id"]), title=c["title"], version=c["current_version"], start_ms=c["start_ms"],
                              end_ms=c["end_ms"], aspect=c["aspect"], best_render_state=c.get("best_render_state")) for c in r]  # fmt: skip

    @server.tool()
    async def get_clip(ctx: Context, clip_id: Id) -> m.Clip:
        """A clip with its renders. A finished final render has a temporary `download_url` for the MP4."""
        return clip(await call(ctx, "get_clip", "GET", f"/clips/{clip_id}"))

    async def _save(ctx: Context, tool: str, clip_id: str, changes: dict[str, Any]) -> m.Clip:
        cur = await call(ctx, tool, "GET", f"/clips/{clip_id}")
        body = {"base_version": cur["current_version"], **changes}
        return clip(await call(ctx, tool, "POST", f"/clips/{clip_id}/versions", json=body))

    @server.tool()
    async def edit_clip(
        ctx: Context,
        clip_id: Id,
        start_ms: Annotated[int | None, Field(ge=0)] = None,
        end_ms: Annotated[int | None, Field(gt=0)] = None,
        aspect: Literal["9:16", "1:1", "16:9"] | None = None,
        title: Annotated[str | None, Field(max_length=200)] = None,
        zoom: Annotated[float | None, Field(ge=1, le=4, description="1 = whole frame, 2 = twice as close.")] = None,
        center_x: Annotated[float | None, Field(ge=0, le=1, description="Where to look, left 0 to right 1.")] = None,
        center_y: Annotated[float | None, Field(ge=0, le=1, description="Where to look, top 0 to bottom 1.")] = None,
        mute: bool | None = None,
    ) -> m.Clip:
        """Change a clip. This saves a NEW version; earlier versions are kept. Only what you pass changes."""
        changes: dict[str, Any] = {
            k: v
            for k, v in {"start_ms": start_ms, "end_ms": end_ms, "aspect": aspect, "title": title}.items()
            if v is not None
        }
        if zoom is not None or center_x is not None or center_y is not None:
            cur = (await call(ctx, "edit_clip", "GET", f"/clips/{clip_id}"))["version"]["crop"]
            keyframes = [
                {"t_ms": 0, "cx": 0.5 if center_x is None else center_x, "cy": 0.5 if center_y is None else center_y}
            ]
            changes["crop"] = {**cur, "zoom": cur.get("zoom", 1) if zoom is None else zoom, "keyframes": keyframes}
        if mute is not None:
            changes["audio"] = {"gain_db": 0, "mute": mute}
        if not changes:
            raise ToolError("Nothing to change. Pass at least one field.")
        return await _save(ctx, "edit_clip", clip_id, changes)

    @server.tool()
    async def generate_captions(
        ctx: Context,
        clip_id: Id,
        template: Annotated[str | None, Field(max_length=100, description="A template name such as 'Karaoke'.")] = None,
    ) -> m.Captions:
        """Choose how the burned-in captions look (a template) and read them back as SRT. Captions come from the real
        transcript words. Without `template` it only reads the current captions. Saving a template makes a new version."""
        name = None
        if template:
            ts = await call(ctx, "generate_captions", "GET", "/templates")
            hit = next((t for t in ts if t["name"].lower() == template.lower()), None)
            if hit is None:
                raise ToolError("Unknown template. Available: " + ", ".join(t["name"] for t in ts))
            c = await _save(ctx, "generate_captions", clip_id, {"caption_template_id": _s(hit["id"])})
            name = hit["name"]
            ver = c.version
        else:
            cur = await call(ctx, "generate_captions", "GET", f"/clips/{clip_id}")
            ver, name = cur["current_version"], cur.get("template_name")
        srt = await call(
            ctx, "generate_captions", "GET", f"/clips/{clip_id}/captions", params={"format": "srt"}, text=True
        )
        return m.Captions(clip_id=clip_id, version=ver, template=name, srt=srt)

    @server.tool()
    async def generate_metadata(
        ctx: Context,
        clip_id: Id,
        platforms: list[Literal["generic", "youtube", "instagram"]] | None = None,
    ) -> m.Started:
        """Have the AI model write a title, description and hashtags per platform. Text a person edited by hand is never
        overwritten. Then call get_clip metadata via the app, or poll get_job_status."""
        r = await call(ctx, "generate_metadata", "POST", f"/clips/{clip_id}/metadata/generate",
                       json={"platforms": platforms or [], "overwrite": False})  # fmt: skip
        return m.Started(reused=False, message="Started. Poll get_job_status.", job=job(r.get("job") or r))

    @server.tool()
    async def get_metadata(ctx: Context, clip_id: Id) -> m.Metadata:
        """The titles, descriptions and hashtags for a clip, with any problems against each platform's limits."""
        r = await call(ctx, "get_metadata", "GET", f"/clips/{clip_id}/metadata")
        out = [m.MetadataText(platform=p, title=v.get("title") or None, description=v.get("description") or None,
                              hashtags=v.get("hashtags", []), edited_by_a_person=v.get("edited", False),
                              problems=v.get("errors", []), warnings=v.get("warnings", []))
               for p, v in r["platforms"].items()]  # fmt: skip
        return m.Metadata(clip_id=clip_id, platforms=out)

    @server.tool()
    async def render_clip(ctx: Context, clip_id: Id, kind: Literal["final", "preview"] = "final") -> m.Started:
        """Render the current version to an MP4 (burned-in captions, loudness normalised, quality-checked). `preview` is
        small and fast. Then poll get_job_status and call get_clip for the download link."""
        r = await call(ctx, "render_clip", "POST", f"/clips/{clip_id}/render", json={"kind": kind})
        rd = r["render"]
        if r["reused"]:
            return m.Started(reused=True, message="An identical render already exists. Call get_clip.")
        return m.Started(
            reused=False, message=f"Render started (id {rd['id']}). Poll get_job_status.", job=job(rd.get("job"))
        )

    # ------------------------------------------------------------------------------------------ status and reports
    @server.tool()
    async def get_job_status(ctx: Context, job_id: Id) -> m.Job:
        """Where a slow task is. `status` is queued, running, succeeded, failed or cancelled, with each stage's progress."""
        j = await call(ctx, "get_job_status", "GET", f"/jobs/{job_id}")
        return m.Job.model_validate({**j, "id": _s(j["id"])})

    @server.tool()
    async def get_usage_report(ctx: Context, days: Annotated[int, Field(ge=1, le=365)] = 30) -> m.UsageReport:
        """AI usage and estimated cost over the last days. Only an administrator's token can read this."""
        r = await call(ctx, "get_usage_report", "GET", "/usage", params={"days": days})

        def money(v: Any) -> str | None:
            return None if v is None else _s(v)

        by_model = [{**x, "cost_est": money(x["cost_est"])} for x in r["by_model"]]
        return m.UsageReport.model_validate({**r, "cost_est_usd": money(r.get("cost_est")), "by_model": by_model})

    @server.tool()
    async def get_storage_report(ctx: Context) -> m.StorageReport:
        """How much storage your videos use, and how many projects, videos and clips there are."""
        d = await call(ctx, "get_storage_report", "GET", "/dashboard")
        return m.StorageReport(storage_bytes=d["storage_bytes"], projects=d["projects"], sources=d["sources"],
                               clips=d["clips"], clips_rendered=d["clips_rendered"])  # fmt: skip
