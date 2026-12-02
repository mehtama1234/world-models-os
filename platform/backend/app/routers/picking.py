"""Prospective matched picking trials. Physical measurements are operator supplied."""

from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException
from pydantic import AwareDatetime, Field, StringConstraints, model_validator
from sqlalchemy import Column, String, Table, UniqueConstraint, select
from sqlalchemy.dialects import postgresql, sqlite

from .. import db
from ..engines.picking_reference import reference
from ..engines.picking_replay import gap_per_minute, replay
from ..schemas import Contract

router = APIRouter(prefix="/picking")
Label = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=180)
]
Probability = Annotated[float, Field(ge=0, le=1)]


class Condition(Contract):
    setup: Label
    incumbent_probability: Probability
    candidate_probability: Probability
    minutes_per_trial: float = Field(gt=0, le=1440)


class Study(Contract):
    metric: Literal["double_pick", "pick_success"] = "double_pick"
    study_key: Label
    cell: Label
    gripper: Label
    incumbent: Label
    candidate: Label
    forecast_source: Label
    conditions: list[Condition] = Field(min_length=1, max_length=24)

    @model_validator(mode="after")
    def distinct(self):
        if self.incumbent == self.candidate or len(
            {c.setup for c in self.conditions}
        ) != len(self.conditions):
            raise ValueError(
                "Supply distinct policy revisions and distinct reset conditions"
            )
        return self


class Measurement(Contract):
    pick_succeeded: bool | None = None
    physical_run_ref: Label
    operator: Label
    measured_at: AwareDatetime
    items_lifted: int = Field(ge=0, le=100, strict=True)
    cycle_seconds: float = Field(gt=0, le=86400)
    intervened: bool


studies = Table(
    "picking_studies",
    db.meta,
    Column("study_key", String(180), primary_key=True),
    Column("artifact", String(80), nullable=False),
    Column("frozen_at", String(48), nullable=False),
)
pairs = Table(
    "picking_pairs",
    db.meta,
    Column("trial", String(64), primary_key=True),
    Column("study", String(80), index=True),
    Column("artifact", String(80), nullable=False),
    Column("cell", String(180)),
    Column("physical_run_ref", String(180)),
    UniqueConstraint("cell", "physical_run_ref"),
)


def insert_once(conn, table, **values):
    dialect = sqlite if conn.dialect.name == "sqlite" else postgresql
    conn.execute(dialect.insert(table).values(**values).on_conflict_do_nothing())


def read_board(conn, study_id):
    study = db.get(conn, study_id, "picking")
    frozen = conn.scalar(
        select(studies.c.frozen_at).where(studies.c.artifact == study_id)
    )
    observations = dict(
        conn.execute(
            select(pairs.c.trial, pairs.c.artifact).where(pairs.c.study == study_id)
        ).all()
    )
    trials = []
    choices = []
    for i, c in enumerate(study["conditions"]):
        group = []
        for role in ("incumbent", "candidate"):
            key = db.digest([study_id, i, role])
            observation = (
                db.get(conn, observations[key], "pick_obs")
                if key in observations
                else None
            )
            trial = {
                "trial_id": key,
                "setup": c["setup"],
                "revision": study[role],
                "role": role,
                "probability": c[role + "_probability"],
                "observation": observation,
            }
            group.append(trial)
        trials.extend(group)
        remaining = [t for t in group if t["observation"] is None]
        if remaining:
            partial = len(remaining) == 1
            score = (
                gap_per_minute(c["incumbent_probability"], c["candidate_probability"], c["minutes_per_trial"])
            )
            # Alternate which policy goes first across setups. Always close an open pair.
            pick = remaining[0] if partial else group[i % 2]
            choices.append(
                (
                    partial,
                    score,
                    -i,
                    {
                        "trial_id": pick["trial_id"],
                        "revision": pick["revision"],
                        "setup": c["setup"],
                        "gap_per_minute": score,
                        "minutes": c["minutes_per_trial"],
                        "reason": "Complete the matched pair"
                        if partial
                        else "Largest predicted outcome probability gap per trial minute",
                    },
                )
            )
    return {
        "study": study,
        "frozen_at": frozen,
        "trials": trials,
        "next_trial": max(choices)[-1] if choices else None,
    }


@router.get("/studies")
def list_studies():
    with db.engine.connect() as conn:
        return [
            dict(r)
            for r in conn.execute(
                select(studies).order_by(studies.c.frozen_at.desc())
            ).mappings()
        ]


@router.post("/studies")
def freeze(req: Study):
    with db.engine.begin() as conn:
        payload = req.model_dump()
        artifact = db.save(
            conn,
            "picking",
            "study_id",
            payload,
            {
                **payload,
                "outcome_rule": "items_lifted >= 2"
                if req.metric == "double_pick"
                else "operator-scored pick success",
                "protocol_version": 1,
            },
        )
        key = artifact["study_id"]
        insert_once(
            conn,
            studies,
            study_key=req.study_key,
            artifact=key,
            frozen_at=datetime.now(UTC).isoformat(),
        )
        if (
            conn.scalar(
                select(studies.c.artifact).where(studies.c.study_key == req.study_key)
            )
            != key
        ):
            raise HTTPException(
                409, "Study already frozen. Use a new study key for revised forecasts."
            )
        return read_board(conn, key)


@router.get("/studies/{study_id}")
def board(study_id: str):
    with db.engine.connect() as conn:
        return read_board(conn, study_id)


@router.post("/studies/{study_id}/trials/{trial_id}/observation")
def record(study_id: str, trial_id: str, req: Measurement):
    with db.engine.begin() as conn:
        board = read_board(conn, study_id)
        trial = next((t for t in board["trials"] if t["trial_id"] == trial_id), None)
        if trial is None:
            raise HTTPException(404, "Unknown frozen trial")
        if (
            not datetime.fromisoformat(board["frozen_at"])
            <= req.measured_at
            <= datetime.now(UTC)
        ):
            raise HTTPException(
                422, "Measurement must occur after freeze and before submission"
            )
        payload = req.model_dump(mode="json")
        double = req.items_lifted >= 2
        outcome = (
            double if board["study"]["metric"] == "double_pick" else req.pick_succeeded
        )
        if outcome is None:
            raise HTTPException(422, "Report whether the physical pick succeeded")
        obs = db.save(
            conn,
            "pick_obs",
            "observation_id",
            {"trial_id": trial_id, **payload},
            {
                **payload,
                "study_id": study_id,
                "trial_id": trial_id,
                "double_pick": double,
                "forecast_error": int(outcome) - trial["probability"],
                "basis": "operator_reported_physical",
            },
        )
        insert_once(
            conn,
            pairs,
            trial=trial_id,
            study=study_id,
            artifact=obs["observation_id"],
            cell=board["study"]["cell"],
            physical_run_ref=req.physical_run_ref,
        )
        if (
            conn.scalar(select(pairs.c.artifact).where(pairs.c.trial == trial_id))
            != obs["observation_id"]
        ):
            raise HTTPException(
                409, "Trial already observed or physical run already used"
            )
        return read_board(conn, study_id)


@router.get("/reference")
def published_reference():
    return reference()


class Replication(Contract):
    study_key: Label


@router.post("/reference/replicate")
def replicate(req: Replication):
    ref = reference()
    pose = ref["next_pose"]
    row = next(r for r in ref["rows"] if r["pose"] == pose)
    return freeze(
        Study(
            study_key=req.study_key,
            metric="pick_success",
            cell=ref["cell"],
            gripper="Google Robot benchmark configuration",
            incumbent=ref["incumbent"],
            candidate=ref["candidate"],
            forecast_source="SIMPLER Visual Matching / " + ref["forecast_sha256"],
            conditions=[
                Condition(
                    setup="Reset one Coke can in the "
                    + pose
                    + " pose, using the SIMPLER protocol",
                    incumbent_probability=row["incumbent_forecast"],
                    candidate_probability=row["candidate_forecast"],
                    minutes_per_trial=1,
                )
            ],
        )
    )


@router.get("/replay")
def historical_picking_replay():
    return replay()
