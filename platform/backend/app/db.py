"""Immutable content-addressed artifacts. A caller owns the transaction."""

import hashlib
import json
from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy import (
    JSON,
    BigInteger,
    Column,
    DateTime,
    Integer,
    MetaData,
    String,
    Table,
    create_engine,
    inspect,
    select,
)
from sqlalchemy.dialects import postgresql, sqlite

from .config import DATABASE_URL, REVIEW

engine = create_engine(DATABASE_URL)
meta = MetaData()
# ``fleet_deployment_`` plus a SHA-256 digest requires 81 characters.
ARTIFACT_ID_CAPACITY = 160
records = Table(
    "artifacts",
    meta,
    Column("id", String(ARTIFACT_ID_CAPACITY), primary_key=True),
    Column("kind", String(32), index=True),
    Column("inputs", JSON, nullable=False),
    Column("result", JSON, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
)
review_chain_lock = Table(
    "review_chain_lock",
    meta,
    Column("id", String(40), primary_key=True),
    Column("revision", Integer, nullable=False),
)
worker_route_counters = Table(
    "worker_route_counters",
    meta,
    Column("counter_name", String(80), primary_key=True),
    Column("value", BigInteger, nullable=False),
)


def migrate_identifier_columns(target_engine=None):
    """Widen legacy PostgreSQL identifier columns before serving traffic."""
    target_engine = target_engine or engine
    if target_engine.dialect.name != "postgresql":
        return
    columns = (
        ("artifacts", "id"),
        ("fleet_states", "deployment_id"),
        ("fleet_event_index", "deployment_id"),
    )
    with target_engine.begin() as conn:
        inspector = inspect(conn)
        for table, name in columns:
            column = next(
                item for item in inspector.get_columns(table)
                if item["name"] == name
            )
            capacity = getattr(column["type"], "length", None)
            if capacity is not None and capacity < ARTIFACT_ID_CAPACITY:
                conn.exec_driver_sql(
                    f'ALTER TABLE "{table}" ALTER COLUMN "{name}" '
                    f'TYPE VARCHAR({ARTIFACT_ID_CAPACITY})'
                )


def digest(value):
    data = json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )
    return hashlib.sha256(data.encode()).hexdigest()


def save(conn, kind, id_key, inputs, outputs):
    sha = digest({"kind": kind, "inputs": inputs, "outputs": outputs})
    ident = kind + "_" + sha
    result = {**outputs, **REVIEW, id_key: ident, "sha256": sha}
    dialect = sqlite if conn.dialect.name == "sqlite" else postgresql
    conn.execute(
        dialect.insert(records)
        .values(
            id=ident,
            kind=kind,
            inputs=inputs,
            result=result,
            created_at=datetime.now(timezone.utc),
        )
        .on_conflict_do_nothing(index_elements=["id"])
    )
    return result


def get(conn, ident, kind):
    row = conn.scalar(
        select(records.c.result).where(records.c.id == ident, records.c.kind == kind)
    )
    if row is None:
        raise HTTPException(404, f"Unknown {kind} artifact")
    return row


def recent(conn, kind, limit=50):
    return list(
        conn.scalars(
            select(records.c.result)
            .where(records.c.kind == kind)
            .order_by(records.c.created_at.desc(), records.c.id)
            .limit(limit)
        )
    )


def lock_review_chain(conn):
    """Serialize appends to the single global Meaning Review receipt chain."""
    dialect = sqlite if conn.dialect.name == "sqlite" else postgresql
    conn.execute(
        dialect.insert(review_chain_lock)
        .values(id="meaning_review", revision=0)
        .on_conflict_do_nothing(index_elements=["id"])
    )
    # On SQLite the insert acquires the database's write lock. On PostgreSQL
    # this row lock serializes transactions that append to the same chain.
    conn.execute(
        select(review_chain_lock.c.id)
        .where(review_chain_lock.c.id == "meaning_review")
        .with_for_update()
    ).scalar_one()


def recent_with_timestamps(conn, kind, limit=50):
    """Return recent artifacts with their persisted creation time in UTC."""
    rows = conn.execute(
        select(records.c.result, records.c.created_at)
        .where(records.c.kind == kind)
        .order_by(records.c.created_at.desc(), records.c.id)
        .limit(limit)
    )
    result = []
    for row in rows:
        created_at = row.created_at
        if created_at.tzinfo is None:
            created_at = created_at.replace(tzinfo=timezone.utc)
        result.append({**row.result, "created_at": created_at.astimezone(timezone.utc).isoformat()})
    return result


def increment_worker_route_counters(conn, increments):
    """Atomically add low-cardinality worker counters in the caller's transaction."""
    if not increments:
        return
    dialect = sqlite if conn.dialect.name == "sqlite" else postgresql
    for counter_name, amount in sorted(increments.items()):
        if not isinstance(counter_name, str) or not counter_name or len(counter_name) > 80:
            raise ValueError("worker route counter name is invalid")
        if not isinstance(amount, int) or isinstance(amount, bool) or amount <= 0:
            raise ValueError("worker route counter increments must be positive integers")
        insert = dialect.insert(worker_route_counters).values(counter_name=counter_name, value=amount)
        conn.execute(insert.on_conflict_do_update(
            index_elements=["counter_name"],
            set_={"value": worker_route_counters.c.value + insert.excluded.value},
        ))


def read_worker_route_counters(conn):
    return dict(conn.execute(select(worker_route_counters.c.counter_name,
                                    worker_route_counters.c.value)).all())
