import os
from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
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
    allow_headers=["content-type"],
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
    torch_bridge,
):
    app.include_router(module.router, prefix="/api/v1")
