import hmac
import os
from starlette.responses import JSONResponse
from time import perf_counter
from contextlib import asynccontextmanager
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, PlainTextResponse
from . import db
from .config import REDIS_URL
from .request_metrics import request_metrics
from .routers import (
    sim,
    wam,
    sandbox,
    truthbench,
    flywheel,
    picking,
    papers,
    pilots,
    residuals,
    acquisition,
    passport,
    kernel,
    fleet,
    workers,
    reviews,
    episodes,
    torch_bridge,
)


@asynccontextmanager
async def lifespan(app):
    db.meta.create_all(db.engine)
    if REDIS_URL:
        from redis.asyncio import Redis

        wam.bus.redis = Redis.from_url(REDIS_URL, decode_responses=True)
    try:
        yield
    finally:
        if wam.bus.redis is not None:
            await wam.bus.redis.aclose()
            wam.bus.redis = None
        db.engine.dispose()


app = FastAPI(title="WorldOS", version="5.0", lifespan=lifespan)


class _TorchActionBodyTooLarge(Exception):
    pass


class TorchActionBodyLimitMiddleware:
    """Bound JSON buffering for the optional image-heavy action endpoint."""

    MAX_BODY_BYTES = 16 * 1024 * 1024

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if (scope.get("type") != "http" or scope.get("method") != "POST"
                or scope.get("path") != "/api/v1/torch/action"):
            await self.app(scope, receive, send)
            return

        headers = dict(scope.get("headers", []))
        raw_length = headers.get(b"content-length")
        if raw_length is not None:
            try:
                content_length = int(raw_length)
            except ValueError:
                response = JSONResponse(status_code=400, content={"detail": "Invalid Content-Length."})
                await response(scope, receive, send)
                return
            if content_length < 0:
                response = JSONResponse(status_code=400, content={"detail": "Invalid Content-Length."})
                await response(scope, receive, send)
                return
            if content_length > self.MAX_BODY_BYTES:
                response = JSONResponse(status_code=413, content={
                    "detail": "Torch action request exceeds the 16 MiB body limit."
                })
                await response(scope, receive, send)
                return

        received = 0
        response_started = False

        async def limited_receive():
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > self.MAX_BODY_BYTES:
                    raise _TorchActionBodyTooLarge()
            return message

        async def tracked_send(message):
            nonlocal response_started
            if message["type"] == "http.response.start":
                response_started = True
            await send(message)

        try:
            await self.app(scope, limited_receive, tracked_send)
        except _TorchActionBodyTooLarge:
            if not response_started:
                response = JSONResponse(status_code=413, content={
                    "detail": "Torch action request exceeds the 16 MiB body limit."
                })
                await response(scope, receive, send)


app.add_middleware(TorchActionBodyLimitMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=os.getenv(
        "WORLDOS_ORIGINS", "http://localhost:3000,http://127.0.0.1:3000"
    ).split(","),
    allow_methods=["GET", "POST"],
    allow_headers=["content-type", "authorization", "x-worldos-reviewer-token"],
)


def _api_auth_configuration():
    required_value = os.getenv("WORLDOS_REQUIRE_API_AUTH", "false").strip().lower()
    true_values = {"1", "true", "yes", "on"}
    false_values = {"0", "false", "no", "off"}
    environment = os.getenv("WORLDOS_ENVIRONMENT", "development").strip().lower()
    expected = os.getenv("WORLDOS_API_TOKEN")
    invalid = (
        environment not in {"development", "test", "staging", "production"}
        or required_value not in true_values | false_values
        or (required_value in true_values and not expected)
        or (environment == "production" and not expected)
        or (expected is not None and (len(expected) < 32 or not expected.isascii()))
    )
    auth_required = bool(expected) or required_value in true_values or environment == "production"
    return expected, auth_required, invalid


@app.middleware("http")
async def authorize_api_writes(request, call_next):
    """Protect every API write when a deployment supplies or requires a gateway token."""
    api_write = request.url.path.startswith("/api/v1/") and request.method not in {
        "GET", "HEAD", "OPTIONS"
    }
    if api_write:
        expected, _, invalid = _api_auth_configuration()
        if invalid:
            return JSONResponse(
                status_code=503,
                content={
                    "detail": "API write authorization is required but not configured correctly."
                },
            )
        if expected:
            authorization = request.headers.get("authorization", "")
            scheme, separator, supplied = authorization.partition(" ")
            if (
                not separator
                or scheme.casefold() != "bearer"
                or not hmac.compare_digest(supplied, expected)
            ):
                return JSONResponse(
                    status_code=401,
                    content={"detail": "Valid bearer authentication is required for API writes."},
                    headers={"WWW-Authenticate": "Bearer"},
                )
    return await call_next(request)


@app.middleware("http")
async def collect_http_metrics(request, call_next):
    """Observe request status and latency using route templates, never raw IDs."""
    started = perf_counter()
    try:
        response = await call_next(request)
    except Exception:
        route = getattr(request.scope.get("route"), "path", "unmatched")
        if request.url.path.startswith("/api/v1/") and route.startswith("/") and not route.startswith("/api/v1/"):
            route = f"/api/v1{route}"
        request_metrics.observe(request.method, route, 500, perf_counter() - started)
        raise
    route = getattr(request.scope.get("route"), "path", "unmatched")
    if request.url.path.startswith("/api/v1/") and route.startswith("/") and not route.startswith("/api/v1/"):
        route = f"/api/v1{route}"
    request_metrics.observe(request.method, route, response.status_code, perf_counter() - started)
    return response


@app.get("/api/v1/metrics", include_in_schema=False)
def prometheus_metrics(request: Request):
    expected, auth_required, invalid = _api_auth_configuration()
    if invalid:
        return JSONResponse(
            status_code=503,
            content={"detail": "Metrics authorization is required but not configured correctly."},
        )
    if auth_required:
        authorization = request.headers.get("authorization", "")
        scheme, separator, supplied = authorization.partition(" ")
        if (
            not separator
            or scheme.casefold() != "bearer"
            or not hmac.compare_digest(supplied, expected or "")
        ):
            return JSONResponse(
                status_code=401,
                content={"detail": "Valid bearer authentication is required for metrics."},
                headers={"WWW-Authenticate": "Bearer"},
            )
    return PlainTextResponse(
        request_metrics.render(),
        media_type="text/plain; version=0.0.4; charset=utf-8",
    )


for module in (
    papers,
    sim,
    wam,
    sandbox,
    truthbench,
    flywheel,
    picking,
    pilots,
    residuals,
    acquisition,
    passport,
    kernel,
    fleet,
    workers,
    reviews,
    episodes,
    torch_bridge,
):
    app.include_router(module.router, prefix="/api/v1")
