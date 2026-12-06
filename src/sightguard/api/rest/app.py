"""REST API (FastAPI). Every route under /v1 requires an API key; only PUBLIC_PATHS are open."""

from __future__ import annotations

import base64
import json
from collections.abc import Callable
from typing import Annotated, Final

import uvicorn
from fastapi import APIRouter, Depends, FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from starlette.datastructures import UploadFile
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from sightguard import __version__
from sightguard.api.errors import HTTP_STATUS
from sightguard.api.rest.schemas import ErrorOut, TransformOut, TransformSpecIn
from sightguard.auth import Principal
from sightguard.auth import Scope as KeyScope
from sightguard.config import Settings
from sightguard.errors import ErrorCode, SightGuardError
from sightguard.logs import configure_logging
from sightguard.service import ImageService

TRANSPORT: Final = "rest"
PUBLIC_PATHS: Final = frozenset({"/healthz", "/openapi.json", "/docs", "/docs/oauth2-redirect"})
MULTIPART_OVERHEAD = 64 * 1024  # boundaries, headers and the JSON spec field
ERROR_RESPONSES: dict[int | str, dict[str, object]] = {
    status: {"model": ErrorOut} for status in sorted(set(HTTP_STATUS.values()))
}


def error_response(code: ErrorCode, message: str) -> JSONResponse:
    headers = {"WWW-Authenticate": "Bearer"} if code is ErrorCode.UNAUTHENTICATED else None
    body = {"error": {"code": code.value, "message": message}}
    return JSONResponse(body, status_code=HTTP_STATUS[code], headers=headers)


class BodyLimitMiddleware:
    """Refuse oversize bodies before they are buffered (SR-03): by Content-Length when declared,
    otherwise by counting streamed chunks."""

    def __init__(self, app: ASGIApp, max_body: int) -> None:
        self.app = app
        self.max_body = max_body

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        declared = dict(scope["headers"]).get(b"content-length")
        if declared is not None and (not declared.isdigit() or int(declared) > self.max_body):
            response = error_response(ErrorCode.PAYLOAD_TOO_LARGE, "request body too large")
            await response(scope, receive, send)
            return
        received = 0

        async def limited_receive() -> Message:
            nonlocal received
            message = await receive()
            received += len(message.get("body", b""))
            if received > self.max_body:
                raise SightGuardError(ErrorCode.PAYLOAD_TOO_LARGE, "request body too large")
            return message

        await self.app(scope, limited_receive, send)


def _service(request: Request) -> ImageService:
    service: ImageService = request.app.state.service
    return service


def require_scope(scope: KeyScope) -> Callable[[Request], Principal]:
    """Dependency factory: authenticate the caller and require one scope (deny by default)."""

    def dependency(request: Request) -> Principal:
        return _service(request).authorize(request.headers.get("authorization"), scope, TRANSPORT)

    return dependency


TransformCaller = Annotated[Principal, Depends(require_scope(KeyScope.TRANSFORM))]


def create_app(settings: Settings, service: ImageService | None = None) -> FastAPI:
    app = FastAPI(title="SightGuard", version=__version__, redoc_url=None)
    app.state.service = service or ImageService(settings)
    app.add_middleware(BodyLimitMiddleware, max_body=settings.limits.max_bytes + MULTIPART_OVERHEAD)

    @app.exception_handler(SightGuardError)
    async def _domain_error(_: Request, exc: SightGuardError) -> JSONResponse:
        return error_response(exc.code, exc.message)

    @app.get("/healthz", tags=["ops"])
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    v1 = APIRouter(prefix="/v1", responses=ERROR_RESPONSES)

    @v1.post("/transform", response_model=TransformOut, tags=["images"])
    async def transform(
        request: Request,
        principal: TransformCaller,
    ) -> TransformOut:
        """Multipart form: `image` (file) and `spec` (JSON, e.g. `{"ops": [...]}`)."""
        # Parsed only after authentication; the route declares no body params on purpose.
        try:
            form = await request.form(max_files=1, max_fields=1, max_part_size=MULTIPART_OVERHEAD)
        except StarletteHTTPException as exc:
            raise SightGuardError(ErrorCode.INVALID_REQUEST, "malformed multipart body") from exc
        upload, raw_spec = form.get("image"), form.get("spec", "{}")
        if not isinstance(upload, UploadFile) or not isinstance(raw_spec, str):
            raise SightGuardError(ErrorCode.INVALID_REQUEST, "expected fields 'image' and 'spec'")
        try:
            spec = TransformSpecIn.model_validate(json.loads(raw_spec)).to_domain()
        except (json.JSONDecodeError, ValidationError) as exc:
            raise SightGuardError(ErrorCode.INVALID_REQUEST, "invalid spec") from exc
        data = await upload.read()
        result = await run_in_threadpool(
            _service(request).transform, principal, data, spec, TRANSPORT
        )
        return TransformOut(
            image=base64.b64encode(result.image).decode(),
            thumbnail=base64.b64encode(result.thumbnail).decode() if result.thumbnail else None,
            width=result.width,
            height=result.height,
        )

    app.include_router(v1)
    return app


def main() -> None:
    configure_logging()
    settings = Settings()  # type: ignore[call-arg]  # values come from the environment
    tls = settings.tls
    uvicorn.run(
        create_app(settings),
        host=settings.rest_host,
        port=settings.rest_port,
        ssl_certfile=tls[0] if tls else None,
        ssl_keyfile=tls[1] if tls else None,
        server_header=False,
        proxy_headers=False,
        limit_concurrency=settings.limits.max_concurrency * 8,
    )
