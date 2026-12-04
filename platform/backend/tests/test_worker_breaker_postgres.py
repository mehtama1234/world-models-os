"""PostgreSQL integration coverage for concurrent worker breaker updates."""

import os
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, delete, select

from app import db
from app.routers import workers as worker_router


@pytest.fixture
def postgres_worker_engine(monkeypatch):
    url = os.getenv("WORLDOS_POSTGRES_TEST_URL")
    if not url:
        pytest.skip("WORLDOS_POSTGRES_TEST_URL is not configured")
    engine = create_engine(url, pool_size=12, max_overflow=0)
    monkeypatch.setattr(db, "engine", engine)
    yield engine
    engine.dispose()


def test_concurrent_failures_are_not_lost(postgres_worker_engine):
    worker_id = f"breaker-concurrency-{uuid4().hex}"
    count = 8
    barrier = Barrier(count)

    with postgres_worker_engine.begin() as conn:
        worker_router._put(conn, worker_id, {
            "worker_id": worker_id,
            "failures": 0,
            "breaker": "CLOSED",
            "breaker_opened_at": None,
        })

    try:
        def record_failure():
            barrier.wait(timeout=10)
            worker_router._record_worker_failure(worker_id)

        with ThreadPoolExecutor(max_workers=count) as pool:
            futures = [pool.submit(record_failure) for _ in range(count)]
            for future in futures:
                future.result(timeout=15)

        with postgres_worker_engine.connect() as conn:
            state = conn.scalar(
                select(worker_router.workers.c.state)
                .where(worker_router.workers.c.worker_id == worker_id)
            )
        assert state["failures"] == count
        assert state["breaker"] == "OPEN"
    finally:
        with postgres_worker_engine.begin() as conn:
            conn.execute(
                delete(worker_router.workers)
                .where(worker_router.workers.c.worker_id == worker_id)
            )
