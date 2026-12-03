import hmac
import os
from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from . import db
from .config import REDIS_URL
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
app.add_middleware(
    CORSMiddleware,
    allow_origins=os.getenv(
        "WORLDOS_ORIGINS", "http://localhost:3000,http://127.0.0.1:3000"
    ).split(","),
    allow_methods=["GET", "POST"],
    allow_headers=["content-type", "authorization"],
)


@app.middleware("http")
async def authorize_api_writes(request, call_next):
    """Protect every API write when a deployment supplies or requires a gateway token."""
    api_write = request.url.path.startswith("/api/v1/") and request.method not in {
        "GET", "HEAD", "OPTIONS"
    }
    if api_write:
        required_value = os.getenv("WORLDOS_REQUIRE_API_AUTH", "false").strip().lower()
        true_values = {"1", "true", "yes", "on"}
        false_values = {"0", "false", "no", "off"}
        environment = os.getenv("WORLDOS_ENVIRONMENT", "development").strip().lower()
        expected = os.getenv("WORLDOS_API_TOKEN")
        if (
            environment not in {"development", "test", "staging", "production"}
            or required_value not in true_values | false_values
            or (required_value in true_values and not expected)
            or (environment == "production" and not expected)
            or (expected is not None and (len(expected) < 32 or not expected.isascii()))
        ):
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
    torch_bridge,
):
    app.include_router(module.router, prefix="/api/v1")
