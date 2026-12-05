"""PostgreSQL integration coverage for concurrent worker breaker updates."""

import os
import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Lock
from time import sleep
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, delete, select

from app import db
from app.config import ROOT
from app.main import readiness
from app.routers import workers as worker_router
from app.routers import reviews as review_router
from app.routers import picking as picking_router
from app.worker_route_metrics import WorkerRouteMetrics, worker_route_metrics


@pytest.fixture
def postgres_worker_engine(monkeypatch):
    url = os.getenv("WORLDOS_POSTGRES_TEST_URL")
    if not url:
        pytest.skip("WORLDOS_POSTGRES_TEST_URL is not configured")
    engine = create_engine(url, pool_size=12, max_overflow=0)
    monkeypatch.setattr(db, "engine", engine)
    yield engine
    engine.dispose()


def test_production_readiness_accepts_reachable_postgresql(postgres_worker_engine, monkeypatch):
    monkeypatch.setenv("WORLDOS_ENVIRONMENT", "production")
    monkeypatch.setenv("WORLDOS_REQUIRE_API_AUTH", "false")
    monkeypatch.setenv("WORLDOS_API_TOKEN", "p" * 32)
    monkeypatch.setenv("WORLDOS_METRICS_TOKEN", "m" * 32)

    response = readiness()

    assert response.status_code == 200
    body = json.loads(response.body)
    assert body["checks"] == {
        "database": "ready",
        "production_persistence": "ready",
        "api_write_authorization": "configured",
        "metrics_scrape_authorization": "configured",
    }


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


def test_concurrent_worker_route_counters_are_durable_and_not_lost(postgres_worker_engine):
    db.meta.create_all(postgres_worker_engine)
    with postgres_worker_engine.begin() as conn:
        conn.execute(delete(db.worker_route_counters))
    count = 16
    barrier = Barrier(count)

    def record_route():
        barrier.wait(timeout=10)
        worker_route_metrics.observe_route("fallback", ["error", "success"])

    with ThreadPoolExecutor(max_workers=count) as pool:
        futures = [pool.submit(record_route) for _ in range(count)]
        for future in futures:
            future.result(timeout=20)

    metrics = WorkerRouteMetrics().render(postgres_worker_engine)
    assert 'worldos_worker_routes_total{outcome="fallback"} 16' in metrics
    assert 'worldos_worker_route_attempts_total{result="error"} 16' in metrics
    assert 'worldos_worker_route_attempts_total{result="success"} 16' in metrics
    with postgres_worker_engine.begin() as conn:
        conn.execute(delete(db.worker_route_counters))


def test_concurrent_meaning_reviews_append_one_verified_chain(postgres_worker_engine, monkeypatch):
    db.meta.create_all(postgres_worker_engine)
    with postgres_worker_engine.begin() as conn:
        conn.execute(delete(db.records).where(db.records.c.kind == "meaning_review"))
        conn.execute(delete(db.review_chain_lock))


    monkeypatch.setenv("WORLDOS_ENVIRONMENT", "test")
    monkeypatch.setenv("WORLDOS_REQUIRE_REVIEWER_AUTH", "false")
    finding = json.loads((ROOT / "papers/findings-ledger.json").read_text())["papers"][0]
    content_hash = hashlib.sha256(json.dumps(
        finding, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).encode()).hexdigest()
    count = 8
    barrier = Barrier(count)
    stats_lock = Lock()
    active = 0
    max_active = 0
    original_recent = db.recent

    def tracked_recent(*args, **kwargs):
        nonlocal active, max_active
        with stats_lock:
            active += 1
            max_active = max(max_active, active)
        sleep(0.02)
        try:
            return original_recent(*args, **kwargs)
        finally:
            with stats_lock:
                active -= 1

    monkeypatch.setattr(db, "recent", tracked_recent)

    def submit(index):
        barrier.wait(timeout=10)
        return review_router.create_review(review_router.ReviewInput(
            target_type="finding",
            target_id=finding["paper_id"],
            content_sha256=content_hash,
            decision="Accept",
            reviewer_identity=f"postgres-reviewer-{index}@example.org",
            rationale=f"Concurrent PostgreSQL review {index}.",
        ))

    with ThreadPoolExecutor(max_workers=count) as pool:
        futures = [pool.submit(submit, index) for index in range(count)]
        receipts = [future.result(timeout=20) for future in futures]

    assert len({receipt["review_id"] for receipt in receipts}) == count
    assert max_active == 1
    result = review_router.verify_review_chain()
    assert result["chain_valid"] is True
    assert len(result["checked"]) == count

    with postgres_worker_engine.begin() as conn:
        conn.execute(delete(db.records).where(db.records.c.kind == "meaning_review"))
        conn.execute(delete(db.review_chain_lock))


def test_concurrent_picking_claims_assign_one_physical_run(postgres_worker_engine):
    db.meta.create_all(postgres_worker_engine)
    cell = f"claim-cell-{uuid4().hex}"
    run_ref = f"claim-run-{uuid4().hex}"
    count = 8
    barrier = Barrier(count)

    def claim(index):
        barrier.wait(timeout=10)
        try:
            with postgres_worker_engine.begin() as conn:
                picking_router.claim_physical_run(
                    conn,
                    cell=cell,
                    physical_run_ref=run_ref,
                    study_id=f"study-{index}",
                    trial_id=f"trial-{index}",
                )
            return index
        except HTTPException as exc:
            assert exc.status_code == 409
            return None

    try:
        with ThreadPoolExecutor(max_workers=count) as pool:
            futures = [pool.submit(claim, index) for index in range(count)]
            winners = [future.result(timeout=20) for future in futures]

        assert sum(winner is not None for winner in winners) == 1
        with postgres_worker_engine.connect() as conn:
            owner = conn.execute(
                select(
                    picking_router.physical_run_claims.c.study,
                    picking_router.physical_run_claims.c.trial,
                ).where(
                    picking_router.physical_run_claims.c.cell == cell,
                    picking_router.physical_run_claims.c.physical_run_ref == run_ref,
                )
            ).one()
        winner = next(value for value in winners if value is not None)
        assert owner.study == f"study-{winner}"
        assert owner.trial == f"trial-{winner}"
    finally:
        with postgres_worker_engine.begin() as conn:
            conn.execute(
                delete(picking_router.physical_run_claims).where(
                    picking_router.physical_run_claims.c.cell == cell,
                    picking_router.physical_run_claims.c.physical_run_ref == run_ref,
                )
            )
