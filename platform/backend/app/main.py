import hmac
import os
from time import perf_counter
from contextlib import asynccontextmanager
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, PlainTextResponse
from pydantic import BaseModel
from . import db
from .config import REDIS_URL
from .request_limits import (
    MODEL_INFERENCE_BODY_LIMIT_BYTES,
    PASSPORT_REQUEST_BODY_LIMIT_BYTES,
    RequestBodyLimitMiddleware,
)
from .request_metrics import request_metrics
from .worker_route_metrics import worker_route_metrics
from .worker_tls_metrics import worker_tls_metrics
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
    dossier,
    arena,
    onboarding,
    retrain,
    loop,
    audit,
    verification,
)


@asynccontextmanager
async def lifespan(app):
    db.meta.create_all(db.engine)
    db.migrate_identifier_columns(db.engine)
    worker_tls_metrics.initialize()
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
app.add_middleware(RequestBodyLimitMiddleware, limits={
    "POST /api/v1/torch/action": MODEL_INFERENCE_BODY_LIMIT_BYTES,
    "POST /api/v1/workers/route": MODEL_INFERENCE_BODY_LIMIT_BYTES,
    "POST /api/v1/passport/issue": PASSPORT_REQUEST_BODY_LIMIT_BYTES,
})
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


def _metrics_auth_configuration():
    api_token, api_required, api_invalid = _api_auth_configuration()
    metrics_token = os.getenv("WORLDOS_METRICS_TOKEN")
    environment = os.getenv("WORLDOS_ENVIRONMENT", "development").strip().lower()
    invalid = api_invalid or (
        metrics_token is not None
        and (len(metrics_token) < 32 or not metrics_token.isascii())
    )
    production_metrics_invalid = environment == "production" and (
        not metrics_token or metrics_token == api_token
    )
    if production_metrics_invalid:
        invalid = True
    expected = metrics_token or api_token
    return expected, bool(metrics_token) or api_required or environment == "production", invalid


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
    expected, auth_required, invalid = _metrics_auth_configuration()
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
        request_metrics.render() + worker_route_metrics.render(db.engine) + worker_tls_metrics.render(),
        media_type="text/plain; version=0.0.4; charset=utf-8",
    )


class ReadinessResponse(BaseModel):
    status: str
    checks: dict[str, str]
    scope: str


@app.get(
    "/api/v1/ready",
    response_model=ReadinessResponse,
    responses={503: {"model": ReadinessResponse, "description": "Application is not ready"}},
    summary="Readiness",
    description="Check application database connectivity, production persistence configuration, and write/metrics authorization configuration. This does not establish external worker, device, partner, billing, reviewer, or physical readiness.",
)
def readiness():
    """Report application DB, production persistence, and API-auth readiness."""
    _, _, auth_invalid = _api_auth_configuration()
    _, metrics_auth_required, metrics_auth_invalid = _metrics_auth_configuration()
    production = os.getenv("WORLDOS_ENVIRONMENT", "development").strip().lower() == "production"
    auth_state = "misconfigured" if auth_invalid else (
        "configured" if os.getenv("WORLDOS_API_TOKEN") else "not_required"
    )
    metrics_auth_state = "misconfigured" if metrics_auth_invalid else (
        "configured" if metrics_auth_required else "not_required"
    )
    database_state = "ready"
    database_backend = getattr(getattr(db.engine, "dialect", None), "name", "unknown")
    try:
        with db.engine.connect() as conn:
            conn.exec_driver_sql("SELECT 1")
    except Exception:
        database_state = "unavailable"

    persistence_state = {
        "postgresql": "ready",
        "sqlite": "development_only",
    }.get(database_backend, "unavailable")
    if not production:
        persistence_state = "not_required"

    checks = {
        "database": database_state,
        "production_persistence": persistence_state,
        "api_write_authorization": auth_state,
        "metrics_scrape_authorization": metrics_auth_state,
    }
    ready = (
        database_state == "ready"
        and not auth_invalid
        and not metrics_auth_invalid
        and (not production or persistence_state == "ready")
    )
    return JSONResponse(
        status_code=200 if ready else 503,
        content={
            "status": "ready" if ready else "not_ready",
            "checks": checks,
            "scope": "application database connectivity, production PostgreSQL persistence, API write and metrics scrape authorization only; external workers, devices, partner evidence, billing, and physical readiness are not checked",
        },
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
    dossier,
    arena,
    onboarding,
    retrain,
    loop,
    audit,
    verification,
):
    app.include_router(module.router, prefix="/api/v1")
