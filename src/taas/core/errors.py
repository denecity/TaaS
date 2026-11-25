"""Error hierarchy shared by every module (IMPLEMENTATION_PLAN 3.6)."""

from __future__ import annotations

from typing import Any, ClassVar


class TaasError(Exception):
    """Base class. `code` is a stable machine-readable string, `details` a JSON-able dict."""

    http_status: ClassVar[int] = 400
    default_code: ClassVar[str] = "error"

    def __init__(self, message: str, *, code: str | None = None, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.code = code or self.default_code
        self.message = message
        self.details: dict[str, Any] = details or {}

    def to_dict(self) -> dict[str, Any]:
        return {"code": self.code, "message": self.message, "details": self.details}

    def __repr__(self) -> str:
        return f"{type(self).__name__}({self.code!r}, {self.message!r})"


class NotFound(TaasError):
    http_status = 404
    default_code = "not_found"


class Conflict(TaasError):
    http_status = 409
    default_code = "conflict"


class ValidationFailed(TaasError):
    http_status = 422
    default_code = "validation_failed"


class TurtleOffline(TaasError):
    http_status = 503
    default_code = "turtle_offline"


class TurtleCommandFailed(TaasError):
    """A firmware request failed (compile/runtime/timeout/aborted...). `details["kind"]` has the error kind."""

    http_status = 502
    default_code = "turtle_command_failed"


class NeedsHelp(TaasError):
    """Raised by skills when they cannot continue without an operator or LLM (task becomes `blocked`)."""

    http_status = 409
    default_code = "needs_help"


class PluginError(TaasError):
    http_status = 500
    default_code = "plugin_error"


class ContentImportError(TaasError):
    http_status = 500
    default_code = "content_import_error"
