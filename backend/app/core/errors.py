"""Application errors, rendered as RFC 9457 problem details."""

from typing import Any


class AppError(Exception):
    status = 400
    code = "bad_request"
    title = "Bad request"

    def __init__(
        self,
        detail: str | None = None,
        *,
        code: str | None = None,
        headers: dict[str, str] | None = None,
        commit: bool = False,
        extra: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(detail or self.title)
        self.detail = detail or self.title
        self.code = code or self.code
        self.headers = headers or {}
        # When set, the unit of work commits before the error propagates. Used where the failure itself
        # must be persisted, such as revoking a session after refresh token reuse.
        self.commit = commit
        self.extra = extra or {}


class Unauthenticated(AppError):
    status, code, title = 401, "unauthenticated", "Authentication required"


class PermissionDenied(AppError):
    status, code, title = 403, "permission_denied", "You do not have permission to do this"

    def __init__(self, detail: str | None = None, *, permission: str | None = None, **kw: Any) -> None:
        super().__init__(detail, **kw)
        self.permission = permission


class NotFound(AppError):
    status, code, title = 404, "not_found", "Not found"


class Conflict(AppError):
    status, code, title = 409, "conflict", "The request conflicts with the current state"


class Unprocessable(AppError):
    status, code, title = 422, "invalid_request", "The request could not be processed"


class TooManyRequests(AppError):
    status, code, title = 429, "rate_limited", "Too many requests. Try again later"


class ServiceUnavailable(AppError):
    status, code, title = 503, "service_unavailable", "The service is temporarily unavailable"
