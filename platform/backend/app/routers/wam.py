from .. import responses as out
import asyncio
import json
from contextlib import asynccontextmanager
from fastapi import APIRouter, BackgroundTasks, WebSocket, WebSocketDisconnect
from sqlalchemy import JSON, Column, String, Table, select, update
from sqlalchemy.dialects import postgresql, sqlite
from .. import db
from ..engines.wam_runtime import likelihood, step
from ..schemas import Wam
from .sim import workers

router = APIRouter(prefix="/wam")
sessions = Table(
    "wam_sessions",
    db.meta,
    Column("id", String(150), primary_key=True),
    Column("tick", JSON),
    Column("sample", JSON),
)


def locked_session(conn, key):
    dialect = sqlite if conn.dialect.name == "sqlite" else postgresql
    conn.execute(
        dialect.insert(sessions)
        .values(id=key)
        .on_conflict_do_nothing(index_elements=["id"])
    )
    return (
        conn.execute(select(sessions).where(sessions.c.id == key).with_for_update())
        .mappings()
        .one()
    )


class Telemetry:
    def __init__(self):
        self.listeners = set()
        self.redis = None

    async def publish(self, item):
        if self.redis is not None:
            await self.redis.xadd(
                "worldos:telemetry", {"tick": json.dumps(item)}, maxlen=1024
            )
        else:
            for q in self.listeners:
                if q.full():
                    q.get_nowait()
                q.put_nowait(item)

    @asynccontextmanager
    async def stream(self):
        if self.redis is not None:
            latest = await self.redis.xrevrange("worldos:telemetry", count=1)
            cursor = latest[0][0] if latest else "0-0"

            async def receive():
                nonlocal cursor
                while True:
                    rows = await self.redis.xread(
                        {"worldos:telemetry": cursor}, count=1, block=1000
                    )
                    if rows:
                        cursor, fields = rows[0][1][0]
                        return json.loads(fields["tick"])

            yield receive
        else:
            q = asyncio.Queue(maxsize=64)
            self.listeners.add(q)
            try:
                yield q.get
            finally:
                self.listeners.discard(q)


bus = Telemetry()


def persist_tick(conn, req, previous=None, verifier=None):
    result = step(req, workers, previous, verifier)
    return db.save(
        conn,
        "tick",
        "tick_id",
        {
            "request": req.model_dump(),
            "previous": (previous or {}).get("tick_id"),
            "verifier": verifier,
        },
        result,
    )


def tick_transaction(req):
    with db.engine.begin() as conn:
        row = locked_session(conn, req.session_id)
        tick = persist_tick(conn, req, row["tick"], row["sample"])
        conn.execute(
            update(sessions).where(sessions.c.id == req.session_id).values(tick=tick)
        )
        return tick


def verify_sample(req, sequence):
    score = likelihood(0 if req.inject_ood_hallucination else 2)
    sample = {
        "sample_sequence": sequence,
        "ood_log_likelihood": score,
        "ood_alert": score < -8,
    }
    with db.engine.begin() as conn:
        old = locked_session(conn, req.session_id)["sample"] or {}
        if sequence > old.get("sample_sequence", 0):
            conn.execute(
                update(sessions)
                .where(sessions.c.id == req.session_id)
                .values(sample=sample)
            )


@router.post("/step")
async def run(req: Wam, background: BackgroundTasks) -> out.Tick:
    tick = await asyncio.to_thread(tick_transaction, req)
    background.add_task(verify_sample, req, tick["sequence"])
    await bus.publish(tick)
    return tick


@router.websocket("/telemetry")
async def telemetry(sock: WebSocket, session_id: str | None = None):
    await sock.accept()
    async with bus.stream() as receive:

        async def forward():
            while True:
                tick = await receive()
                if session_id is None or tick["session_id"] == session_id:
                    await sock.send_json(tick)

        async def disconnect():
            while True:
                if (await sock.receive())["type"] == "websocket.disconnect":
                    return

        tasks = [asyncio.create_task(forward()), asyncio.create_task(disconnect())]
        try:
            done, pending = await asyncio.wait(
                tasks, return_when=asyncio.FIRST_COMPLETED
            )
            for task in done:
                task.result()
        except WebSocketDisconnect:
            pass
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
