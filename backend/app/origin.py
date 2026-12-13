"""Cross-site request forgery protection: check `Origin` on every request that can change data.

fastapi-users has no CSRF protection of its own (D-008). Browsers send `Origin` with every
request that is not GET or HEAD, and a page cannot forge it. A missing header is refused too, so
scripts have to send it themselves. GET endpoints must therefore never change anything.
"""

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

_SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


class OriginCheck:
    def __init__(self, app: ASGIApp, allowed: frozenset[str]) -> None:
        self.app = app
        self.allowed = allowed

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope["method"] not in _SAFE_METHODS:
            origins = [value for name, value in scope["headers"] if name == b"origin"]
            if len(origins) != 1 or origins[0].decode("latin-1") not in self.allowed:
                refusal = JSONResponse({"detail": "ORIGIN_NOT_ALLOWED"}, status_code=403)
                await refusal(scope, receive, send)
                return
        await self.app(scope, receive, send)
