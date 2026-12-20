from __future__ import annotations

from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse


class WPError(Exception):
    """Mirrors WordPress WP_Error JSON serialization for REST compatibility."""

    def __init__(
        self,
        code: str,
        message: str,
        status: int = 400,
        data: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        payload = {"status": status}
        if data:
            payload.update(data)
        self.data = payload

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "message": self.message,
            "data": self.data,
        }


def register_wp_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(WPError)
    async def _handle_wp_error(_request: Request, exc: WPError) -> JSONResponse:
        return JSONResponse(status_code=exc.status, content=exc.to_dict())
