import logging
import secrets
from urllib.parse import urlsplit

from fastmcp.server.auth import AccessToken, TokenVerifier
from starlette.responses import PlainTextResponse
from starlette.types import ASGIApp, Receive, Scope, Send

logger = logging.getLogger(__name__)
_LOOPBACK = frozenset({"localhost", "127.0.0.1", "::1"})


class SharedTokenVerifier(TokenVerifier):
    def __init__(self, token: str) -> None:
        super().__init__()
        self._token = token

    async def verify_token(self, token: str) -> AccessToken | None:
        if not secrets.compare_digest(token.encode(), self._token.encode()):
            return None
        return AccessToken(token=token, client_id="tmuxbus-owner", scopes=[])


class BrowserOriginGuard:
    """Refuse requests a browser sends on behalf of a page from another site.

    Only browsers add an Origin header. Without a bearer token, a page whose domain is
    re-pointed at loopback could otherwise call every tool, so its origin must be
    loopback or explicitly allowed. Agents and gateways send no Origin and pass through.
    """

    def __init__(self, app: ASGIApp, allowed: frozenset[str] = frozenset()) -> None:
        self.app = app
        self.allowed = frozenset(origin.rstrip("/").lower() for origin in allowed)

    def _permits(self, origin: str) -> bool:
        if origin.rstrip("/").lower() in self.allowed:
            return True
        try:
            parsed = urlsplit(origin)
            return parsed.scheme in {"http", "https"} and parsed.hostname in _LOOPBACK
        except ValueError:
            return False

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            for name, value in scope["headers"]:
                origin = value.decode("latin-1")
                if name == b"origin" and not self._permits(origin):
                    logger.warning(
                        "Refused a browser request from origin %r; "
                        "list it in TMUXBUS_ALLOWED_ORIGINS if it is yours",
                        origin[:200],
                    )
                    response = PlainTextResponse("Origin not allowed", status_code=403)
                    await response(scope, receive, send)
                    return
        await self.app(scope, receive, send)
