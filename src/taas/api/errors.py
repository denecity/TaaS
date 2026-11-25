"""Maps `TaasError` and unexpected exceptions to `{"error": {...}}` responses (IMPLEMENTATION_PLAN 3.6)."""

from __future__ import annotations

import logging
import secrets

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from taas.core import TaasError

log = logging.getLogger("taas.api")


class ErrorBody(BaseModel):
    code: str
    message: str
    details: dict[str, object] = {}


class ErrorResponse(BaseModel):
    """Every error response has this shape."""

    error: ErrorBody


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(TaasError)
    async def _taas_error(_: Request, exc: TaasError) -> JSONResponse:  # pyright: ignore[reportUnusedFunction]
        return JSONResponse(status_code=exc.http_status, content={"error": exc.to_dict()})

    @app.exception_handler(RequestValidationError)
    async def _validation(_: Request, exc: RequestValidationError) -> JSONResponse:  # pyright: ignore[reportUnusedFunction]
        errors = [
            {"loc": list(e.get("loc", ())), "msg": str(e.get("msg", "")), "type": str(e.get("type", ""))}
            for e in exc.errors()
        ]
        return JSONResponse(
            status_code=422,
            content={
                "error": {"code": "validation_failed", "message": "invalid request", "details": {"errors": errors}}
            },
        )

    @app.exception_handler(Exception)
    async def _internal(_: Request, exc: Exception) -> JSONResponse:  # pyright: ignore[reportUnusedFunction]
        trace_id = secrets.token_hex(6)
        log.exception("unhandled error (trace %s)", trace_id, exc_info=exc)
        return JSONResponse(
            status_code=500,
            content={"error": {"code": "internal", "message": "internal error", "details": {"trace_id": trace_id}}},
        )
