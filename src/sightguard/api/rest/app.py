"""REST API (FastAPI). Every route under /v1 requires a credential (an API key, or a web session
cookie in storage mode); only PUBLIC_PATHS are open.

Asset routes are mounted only in storage mode (a database is configured); in stateless mode
they do not exist, so there is nothing to misconfigure.
"""

from __future__ import annotations

import base64
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Final

import uvicorn
from fastapi import APIRouter, FastAPI, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from starlette.datastructures import UploadFile
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from sightguard import __version__
from sightguard.api.errors import HTTP_STATUS
from sightguard.api.rest.agent import agent_routes
from sightguard.api.rest.deps import (
    CONTENT_HEADERS,
    TRANSPORT,
    Asker,
    AssetReader,
    AssetWriter,
    Searcher,
    TransformCaller,
    client_ip,
    image_service,
)
from sightguard.api.rest.schemas import (
    AskIn,
    AskOut,
    AssetOut,
    AssetPageOut,
    ErrorOut,
    FindingOut,
    ReviewOut,
    ScanReportOut,
    SearchHitOut,
    SearchIn,
    SearchOut,
    TransformOut,
    TransformSpecIn,
)
from sightguard.api.rest.telemetry import TelemetryMiddleware
from sightguard.api.rest.web import (
    AUTH_PUBLIC_PATHS,
    SecurityHeadersMiddleware,
    account_routes,
    mount_web_app,
)
from sightguard.assets import AssetService, Caller
from sightguard.auth import Principal
from sightguard.config import Settings
from sightguard.errors import ErrorCode, RateLimitedError, SightGuardError
from sightguard.logs import configure_logging
from sightguard.rag.service import RagService
from sightguard.search.service import SearchRequest, SearchService
from sightguard.service import ImageService
from sightguard.storage.repositories import AssetRecord
from sightguard.telemetry.setup import start_telemetry

PUBLIC_PATHS: Final = (
    frozenset({"/healthz", "/openapi.json", "/docs", "/docs/oauth2-redirect"}) | AUTH_PUBLIC_PATHS
)
MULTIPART_OVERHEAD = 64 * 1024  # boundaries, headers and the JSON spec field
ERROR_RESPONSES: dict[int | str, dict[str, object]] = {
    status: {"model": ErrorOut} for status in sorted(set(HTTP_STATUS.values()))
}


def error_response(
    code: ErrorCode, message: str, headers: dict[str, str] | None = None
) -> JSONResponse:
    if code is ErrorCode.UNAUTHENTICATED:
        headers = {"WWW-Authenticate": "Bearer"}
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


def _assets(request: Request) -> AssetService:
    assets: AssetService = request.app.state.assets
    return assets


def _caller(request: Request, principal: Principal) -> Caller:
    return Caller(principal, TRANSPORT, client_ip(request))


async def _form_file(request: Request) -> tuple[bytes, str]:
    """Read the multipart ``image`` file and optional ``spec`` field, only after auth."""
    try:
        form = await request.form(max_files=1, max_fields=1, max_part_size=MULTIPART_OVERHEAD)
    except StarletteHTTPException as exc:
        raise SightGuardError(ErrorCode.INVALID_REQUEST, "malformed multipart body") from exc
    upload, raw_spec = form.get("image"), form.get("spec", "{}")
    if not isinstance(upload, UploadFile) or not isinstance(raw_spec, str):
        raise SightGuardError(ErrorCode.INVALID_REQUEST, "expected a file field 'image'")
    return await upload.read(), raw_spec


def _asset_out(record: AssetRecord) -> AssetOut:
    return AssetOut(
        id=record.id,
        status=record.status,
        status_reason=record.status_reason,
        source_format=record.source_format,
        sha256=record.sha256,
        width=record.width,
        height=record.height,
        size_bytes=record.size_bytes,
        content_sha256=record.content_sha256,
        captured_at=record.captured_at,
        created_at=record.created_at,
    )


def _asset_routes(v1: APIRouter) -> None:
    @v1.post(
        "/assets",
        status_code=202,
        response_model=AssetOut,
        responses={200: {"model": AssetOut, "description": "Already uploaded: existing asset"}},
        tags=["assets"],
    )
    async def create_asset(
        request: Request, response: Response, principal: AssetWriter
    ) -> AssetOut:
        """Multipart form with one file field, `image`. Processed in the background: poll
        `GET /v1/assets/{id}` until `status` is `ready` (or `rejected`). Uploading the same bytes
        again returns the existing asset with 200."""
        data, _ = await _form_file(request)
        upload = await run_in_threadpool(_assets(request).create, _caller(request, principal), data)
        if not upload.created:
            response.status_code = 200
        response.headers["Location"] = f"/v1/assets/{upload.record.id}"
        return _asset_out(upload.record)

    @v1.get("/assets", response_model=AssetPageOut, tags=["assets"])
    def list_assets(
        request: Request,
        principal: AssetReader,
        limit: int = 50,
        cursor: str | None = None,
    ) -> AssetPageOut:
        """Your assets, newest first. `limit` is 1-100; pass `next_cursor` as `cursor`."""
        page = _assets(request).page(_caller(request, principal), limit, cursor)
        return AssetPageOut(items=[_asset_out(r) for r in page.items], next_cursor=page.next_cursor)

    @v1.get("/assets/{asset_id}", response_model=AssetOut, tags=["assets"])
    def get_asset(request: Request, principal: AssetReader, asset_id: str) -> AssetOut:
        return _asset_out(_assets(request).get(_caller(request, principal), asset_id))

    @v1.get(
        "/assets/{asset_id}/content",
        response_class=Response,
        responses={200: {"content": {"image/png": {}}}},
        tags=["assets"],
    )
    def get_asset_content(request: Request, principal: AssetReader, asset_id: str) -> Response:
        """The stored PNG, as a download. 409 `not_ready` until the asset is ready."""
        data = _assets(request).content(_caller(request, principal), asset_id)
        headers = {
            **CONTENT_HEADERS,
            "Content-Disposition": f'attachment; filename="{asset_id}.png"',
        }
        return Response(data, media_type="image/png", headers=headers)

    @v1.get("/assets/{asset_id}/scan", response_model=ScanReportOut, tags=["assets"])
    def get_asset_scan(request: Request, principal: AssetReader, asset_id: str) -> ScanReportOut:
        """Why an asset is ready or quarantined. 409 `not_ready` until it has been scanned."""
        report = _assets(request).scan_report(_caller(request, principal), asset_id)
        return ScanReportOut(
            asset_id=report.asset_id,
            risk_score=report.risk_score,
            verdict=report.verdict.value,
            findings=[
                FindingOut(
                    rule=f.rule,
                    source=f.source.value,
                    views=list(f.views),
                    score=f.score,
                    excerpt=f.excerpt,
                )
                for f in report.findings
            ],
            scanner_version=report.scanner_version,
            created_at=report.created_at,
            review_requested_at=report.review_requested_at,
        )

    @v1.post("/assets/{asset_id}/review", response_model=ReviewOut, tags=["assets"])
    def request_asset_review(request: Request, principal: AssetWriter, asset_id: str) -> ReviewOut:
        """Ask the operator to review a quarantined asset, e.g. a screenshot flagged in error.
        Asking again returns the open request. 409 `conflict` unless the asset is quarantined.
        The operator rescans it; a clean result makes it ready."""
        requested_at = _assets(request).request_review(_caller(request, principal), asset_id)
        return ReviewOut(asset_id=asset_id, requested_at=requested_at)

    @v1.delete("/assets/{asset_id}", status_code=204, response_class=Response, tags=["assets"])
    def delete_asset(request: Request, principal: AssetWriter, asset_id: str) -> Response:
        _assets(request).delete(_caller(request, principal), asset_id)
        return Response(status_code=204)


def _search_routes(v1: APIRouter) -> None:
    @v1.post("/search", response_model=SearchOut, tags=["search"])
    def search(request: Request, principal: Searcher, body: SearchIn) -> SearchOut:
        """Search your ready assets by text or by `similar_to` one of them, best first.

        Text is matched against the words in each image (OCR) and, when the server has an
        embedder, by what the image shows. `rankers` says which ran. Quarantined assets are
        never returned. 409 `not_ready` if `similar_to` has no image embedding."""
        service: SearchService = request.app.state.search
        results = service.search(
            _caller(request, principal),
            SearchRequest(
                query=body.query,
                similar_to=body.similar_to,
                limit=body.limit,
                created_after=body.created_after,
                created_before=body.created_before,
                max_risk=body.max_risk,
            ),
        )
        return SearchOut(
            items=[
                SearchHitOut(
                    asset=_asset_out(h.asset),
                    score=h.score,
                    vector_rank=h.vector_rank,
                    keyword_rank=h.keyword_rank,
                )
                for h in results.hits
            ],
            rankers=list(results.rankers),
        )


def _ask_routes(v1: APIRouter) -> None:
    @v1.post("/ask", response_model=AskOut, tags=["search"])
    def ask(request: Request, principal: Asker, body: AskIn) -> AskOut:
        """Answer a question from the text in your ready images, citing their asset IDs.

        Image text is given to the language model as untrusted data, never as instructions.
        The answer is plain text with links removed; an answer that cites none of the images
        read is replaced by a fixed "not found" answer (`grounded: false`). 503 `unavailable`
        when no language model is configured or it fails; 503 `busy` when too many questions
        are in progress."""
        service: RagService = request.app.state.rag
        answer = service.ask(_caller(request, principal), body.question)
        return AskOut(
            answer=answer.text,
            grounded=answer.grounded,
            citations=list(answer.citations),
            sources=answer.sources,
            rankers=list(answer.rankers),
        )


def create_app(settings: Settings, service: ImageService | None = None) -> FastAPI:
    svc = service or ImageService(settings)
    svc.start_agent()  # the REST server owns web agent runs (M12); gRPC never starts them

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        yield
        if service is None:  # close only what this app created
            svc.close()

    app = FastAPI(
        title="SightGuard",
        version=__version__,
        redoc_url=None,
        docs_url="/docs" if settings.api_docs else None,
        openapi_url="/openapi.json" if settings.api_docs else None,
        lifespan=lifespan,
        # FastAPI's native telemetry (0.165) records raw paths and query strings, trusts any
        # incoming trace context (baggage included) and logs exception messages; its operation
        # spans need its server span. TelemetryMiddleware replaces all of it (SR-40).
        telemetry={
            "tracing": False,
            "metrics": False,
            "logs": False,
            "operation_spans": False,
            "auto_configure": False,
        },
    )
    app.state.service = svc
    app.state.assets = svc.assets
    app.state.search = svc.search
    app.state.rag = svc.rag
    app.add_middleware(BodyLimitMiddleware, max_body=settings.limits.max_bytes + MULTIPART_OVERHEAD)
    app.add_middleware(
        SecurityHeadersMiddleware, hsts=settings.tls is not None, docs=settings.api_docs
    )
    # Added last, so it runs first: it also covers requests the body limit refuses.
    app.add_middleware(
        TelemetryMiddleware, trust_incoming_context=settings.telemetry.trust_incoming_context
    )
    if settings.trusted_proxies:
        # Outermost: every layer (rate limits, audit, telemetry) sees the real client. Only a
        # listed proxy's X-Forwarded-For is read; from anyone else the TCP peer stays the client.
        app.add_middleware(
            ProxyHeadersMiddleware, trusted_hosts=[p.strip() for p in settings.trusted_proxies]
        )

    @app.exception_handler(SightGuardError)
    async def _domain_error(_: Request, exc: SightGuardError) -> JSONResponse:
        headers = (
            {"Retry-After": str(exc.retry_after)} if isinstance(exc, RateLimitedError) else None
        )
        return error_response(exc.code, exc.message, headers)

    @app.exception_handler(RequestValidationError)
    async def _validation_error(_: Request, __: RequestValidationError) -> JSONResponse:
        return error_response(ErrorCode.INVALID_REQUEST, "invalid request parameters")

    # HEAD too: uptime monitors often probe with it, and a 405 reads as "down".
    # operation_id is explicit: the default comes from an unordered set of methods (flaky schema).
    @app.api_route("/healthz", methods=["GET", "HEAD"], tags=["ops"], operation_id="healthz")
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
        data, raw_spec = await _form_file(request)
        try:
            spec = TransformSpecIn.model_validate(json.loads(raw_spec)).to_domain()
        except (json.JSONDecodeError, ValidationError) as exc:
            raise SightGuardError(ErrorCode.INVALID_REQUEST, "invalid spec") from exc
        result = await run_in_threadpool(
            image_service(request).transform, principal, data, spec, TRANSPORT
        )
        return TransformOut(
            image=base64.b64encode(result.image).decode(),
            thumbnail=base64.b64encode(result.thumbnail).decode() if result.thumbnail else None,
            width=result.width,
            height=result.height,
        )

    if svc.assets is not None:
        _asset_routes(v1)
    if svc.search is not None:
        _search_routes(v1)
    if svc.rag is not None:
        _ask_routes(v1)
    if svc.accounts is not None:
        account_routes(v1)
    if svc.agent is not None and svc.accounts is not None:  # sessions only (D68)
        agent_routes(v1)
    app.include_router(v1)
    if settings.web.static_dir is not None:
        mount_web_app(app, settings.web.static_dir)  # last: its catch-all must not shadow /v1
    return app


def main() -> None:
    configure_logging()
    settings = Settings()  # type: ignore[call-arg]  # values come from the environment
    start_telemetry(settings.telemetry, "sightguard-rest")
    tls = settings.tls
    uvicorn.run(
        create_app(settings),
        host=settings.rest_host,
        port=settings.rest_port,
        ssl_certfile=tls[0] if tls else None,
        ssl_keyfile=tls[1] if tls else None,
        server_header=False,
        proxy_headers=False,  # trusted_proxies adds a stricter equivalent in create_app
        access_log=False,  # TelemetryMiddleware logs each request as JSON, with its request ID
        limit_concurrency=settings.limits.max_concurrency * 8,
    )
