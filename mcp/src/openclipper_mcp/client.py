"""The only way this package talks to OpenClipper: its REST API, with the caller's token. Errors become short messages a
person (or Claude) can act on; the token never appears in them."""

from __future__ import annotations

from typing import Any

import httpx


class ApiError(Exception):
    """The API said no, or could not be reached. `str()` is safe to show."""

    def __init__(self, message: str, *, code: str = "error", status: int = 0) -> None:
        super().__init__(message)
        self.code, self.status = code, status


class Rest:
    def __init__(
        self, base_url: str, timeout_s: float = 60.0, transport: httpx.AsyncBaseTransport | None = None
    ) -> None:
        self._http = httpx.AsyncClient(
            base_url=base_url, timeout=timeout_s, transport=transport, follow_redirects=False
        )

    async def aclose(self) -> None:
        await self._http.aclose()

    async def call(
        self,
        method: str,
        path: str,
        token: str,
        *,
        tool: str,
        params: dict[str, Any] | None = None,
        json: Any = None,
        headers: dict[str, str] | None = None,
        text: bool = False,
    ) -> Any:
        if not token:
            raise ApiError(
                "No API token. Make one in OpenClipper under API tokens and give it to this server.", code="no_token"
            )
        h = {
            "Authorization": f"Bearer {token}",
            "X-MCP-Tool": tool,
            "User-Agent": "openclipper-mcp/0.1",
            **(headers or {}),
        }
        clean = {k: v for k, v in (params or {}).items() if v is not None}
        try:
            r = await self._http.request(method, f"/api/v1{path}", headers=h, params=clean or None, json=json)
        except httpx.TimeoutException:
            raise ApiError("OpenClipper did not answer in time.", code="timeout") from None
        except httpx.HTTPError as exc:
            raise ApiError(f"Could not reach OpenClipper ({type(exc).__name__}).", code="unreachable") from None
        if r.status_code == 204:
            return None
        if text and r.is_success:
            return r.text
        try:
            body = r.json()
        except ValueError:
            body = None
        if r.is_success:
            return body
        if isinstance(body, dict) and "message" in body:
            code = str(body.get("code", "error"))
            msg = str(body["message"])
            if body.get("details") and code in ("insufficient_scope", "version_conflict"):
                msg += f" ({body['details']})"
            if r.status_code == 429 and (ra := r.headers.get("retry-after")):
                msg += f" Try again in {ra} seconds."
            raise ApiError(msg, code=code, status=r.status_code)
        raise ApiError(f"OpenClipper answered HTTP {r.status_code}.", status=r.status_code)
