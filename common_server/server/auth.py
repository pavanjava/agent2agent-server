import hmac
from contextvars import ContextVar

from starlette.requests import Request

from common_server.types import JSONRPCError

# Identity of the caller of the current request, set by A2AServer. None when no authentication is configured.
current_caller: ContextVar[str | None] = ContextVar("a2a_current_caller", default=None)


class TaskError(Exception):
    """Raised by the task manager to answer a request with a JSON-RPC error."""

    def __init__(self, error: JSONRPCError):
        super().__init__(error.message)
        self.error = error


def bearer_auth(tokens: dict[str, str]):
    """Build an `authenticate` hook from a {token: caller_id} mapping."""
    if not tokens or not all(tokens) or not all(tokens.values()):
        raise ValueError("tokens and caller ids must be non-empty")

    def authenticate(request: Request) -> str | None:
        scheme, _, token = request.headers.get("authorization", "").partition(" ")
        if scheme.lower() != "bearer":
            return None
        for expected, caller in tokens.items():
            if hmac.compare_digest(token.encode(), expected.encode()):
                return caller
        return None

    return authenticate
