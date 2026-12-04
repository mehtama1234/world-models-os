"""Immutable content-addressed artifacts. A caller owns the transaction."""

import hashlib
import json
from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy import (
    JSON,
    Column,
    DateTime,
    Integer,
    MetaData,
    String,
    Table,
    create_engine,
    select,
)
from sqlalchemy.dialects import postgresql, sqlite

from .config import DATABASE_URL, REVIEW

engine = create_engine(DATABASE_URL)
meta = MetaData()
records = Table(
    "artifacts",
    meta,
    Column("id", String(80), primary_key=True),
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
