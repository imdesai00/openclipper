# Using OpenClipper from Claude (MCP)

OpenClipper ships an MCP server so Claude can run the clipping workflow for you: add a video, transcribe it, find highlights,
make and edit clips, write titles, render, and give you the download link. It calls OpenClipper's own REST API with **your**
API token. It has no database access, and **nothing it does publishes anything** (publishing is not built).

What was verified, and what was not, is in [`PROGRESS.md`](PROGRESS.md) (Milestone 9). In short: the whole workflow was driven
through the tools with the MCP SDK's own client, over stdio and over HTTP, against a real stack. **Claude Desktop itself was not
run**, so treat the Claude Desktop steps below as untested by us.

## 1. Make a token
Sign in, open **API tokens** in the sidebar, name it, tick what it may do, pick how long it lasts (at most one year) and press
**Make token**. It is shown once. A token:
- acts as **you**, never with more than your account has (a viewer's token cannot create anything);
- has up to three permissions: *read*, *write*, *delete* (none implies another);
- can reach projects, videos, highlights, clips, templates, reports, automation rules and notifications, and **nothing else**: not
  sign-in, users, tokens, AI providers or keys, settings, the emergency pause, webhooks or uploads;
- is limited to 120 requests a minute (admin setting `API_TOKEN_RATE_LIMIT_PER_MINUTE`);
- is recorded: every call, allowed or refused, is written to the audit log with the tool name (never the token).

## 2. Claude Desktop (local, stdio)
Needs [uv](https://docs.astral.sh/uv/). Add to `claude_desktop_config.json` (the page shows this with your token filled in):

```json
{
  "mcpServers": {
    "openclipper": {
      "command": "uv",
      "args": ["run", "--project", "/path/to/openclipper/mcp", "openclipper-mcp", "stdio"],
      "env": { "OPENCLIPPER_URL": "http://127.0.0.1:8080", "OPENCLIPPER_TOKEN": "ocp_..." }
    }
  }
}
```
`OPENCLIPPER_URL` is where you open OpenClipper in a browser. Restart Claude Desktop. If the token is missing the server refuses
to start and says why.

## 3. HTTP (a client that can send a header)
```bash
docker compose --profile mcp up -d mcp
```
It listens on `127.0.0.1:8765` (plain HTTP, path `/mcp`). **Each caller sends their own token** as `Authorization: Bearer ocp_...`;
the server keeps no token of its own, and two callers never see each other's data. A request with an unknown `Host` header is
refused (DNS-rebinding protection); add your own hostname to `MCP_ALLOWED_HOSTS` if you put it behind a proxy.
`scripts/mcp_smoke.py` checks a running container end to end.

## 4. Remote access, and what does not work yet
**Claude's custom connectors require OAuth, and OpenClipper does not implement it** (DECISIONS D-082). So a Claude custom
connector cannot use this server today. What you can do is put HTTPS in front of port 8765 for a client that sends a bearer
header. Examples (not tested here; check each vendor's current documentation):
- Caddy: `mcp.example.com { reverse_proxy 127.0.0.1:8765 }`, and set `MCP_ALLOWED_HOSTS=mcp.example.com`.
- Cloudflare Tunnel: `cloudflared tunnel --url http://127.0.0.1:8765`.
- Tailscale Funnel: `tailscale funnel 8765`.

Anyone who can reach that address and holds a valid token can use your OpenClipper as that person. Keep tokens short-lived.

## 5. The tools (21)
| Tool | What it does |
|---|---|
| `list_projects`, `create_project` | Projects (paginated list). |
| `add_video_source` | Adds a video **from a link** (direct or YouTube). The person must have told Claude they have the right to use it. Files cannot go through a tool call: Claude sends you to the project page to upload. |
| `list_sources`, `get_source_status` | Videos and whether they are ready. |
| `start_video_analysis` | Transcribes on this machine. A transcript that exists is kept (you may have edited it) unless `force` is set. |
| `get_transcript` | The transcript in parts (`offset`, `limit`). |
| `find_highlights`, `get_highlights` | Ask the AI model for clip suggestions, then read them. Scores are AI relevance, not predicted views. |
| `create_clip`, `list_clips`, `get_clip` | Make a clip from a highlight or a time range; see its renders; the download link is temporary. |
| `edit_clip` | Trim, shape (9:16, 1:1, 16:9), zoom and where to look, mute, title. Saves a **new version**. |
| `generate_captions` | Choose a caption template and read the captions back as SRT. |
| `generate_metadata`, `get_metadata` | Titles, descriptions and hashtags per platform, checked against that platform's limits. |
| `render_clip` | Render the current version; poll `get_job_status`. |
| `get_job_status` | Progress of any slow task. |
| `get_usage_report` | AI usage and estimated cost (admin tokens only). |
| `get_storage_report` | Storage used and counts. |
| `delete_project` | **Two steps.** The first call deletes nothing and returns a summary and a code; only a second call with that code (valid 5 minutes, one use, one project) deletes. The server also enforces this, so a token cannot skip it by calling the API directly. |

There is **no `publish_clip` or `schedule_clip`**: publishing is not built.

## 6. Limits to know about
- No OAuth (so no Claude custom connector). No path import. No upload through a tool.
- Tools return what the REST API returns, trimmed; very long transcripts come in parts.
- A render of a long clip takes as long as it takes; Claude has to poll.
- The audit log is in the database (`audit_logs`, `actor_kind = mcp`); there is no screen for it yet.
