"""Prospective matched picking trials. Physical measurements are operator supplied."""

from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException
from pydantic import AwareDatetime, Field, StringConstraints, model_validator
from sqlalchemy import Column, String, Table, UniqueConstraint, select, update
from sqlalchemy.dialects import postgresql, sqlite

from .. import db
from ..engines.picking_reference import reference
from ..engines.picking_replay import gap_per_minute, replay
from ..engines.release import study_release
from ..engines.promotion_replay import promotion_replay
from ..engines.release_benchmark import benchmark, site_transfer
from ..schemas import Contract
from .episodes import manifest_binding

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


class ReleaseRule(Contract):
    allowed_regressed_pairs: int | None = Field(default=None, ge=0, strict=True)
    miss_cost: float = Field(default=10, gt=0, allow_inf_nan=False)
    unnecessary_hold_cost: float = Field(default=1, gt=0, allow_inf_nan=False)
    allowed_failed_pairs: int = Field(ge=0, strict=True)


class Study(Contract):
    release_rule: ReleaseRule | None = None
    site: Label | None = None
    task_family: Label | None = None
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
        if self.release_rule and self.release_rule.allowed_failed_pairs >= len(self.conditions):
            raise ValueError("The failure allowance must be smaller than the checklist")
        if (self.release_rule and self.release_rule.allowed_regressed_pairs is not None and
                self.release_rule.allowed_regressed_pairs > len(self.conditions)):
            raise ValueError("The paired loss allowance exceeds the number of conditions")
        if self.incumbent == self.candidate or len(
            {c.setup for c in self.conditions}
        ) != len(self.conditions):
            raise ValueError(
                "Supply distinct policy revisions and distinct reset conditions"
            )
        return self


class Measurement(Contract):
    reset_seconds: float | None = Field(default=None, ge=0, le=86400)
    operator_seconds: float | None = Field(default=None, ge=0, le=86400)
    inference_usd: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    pick_succeeded: bool | None = None
    physical_run_ref: Label
    episode_manifest_id: str | None = Field(default=None, min_length=1, max_length=100)
    operator: Label
    measured_at: AwareDatetime
    items_lifted: int = Field(ge=0, le=100, strict=True)
    cycle_seconds: float = Field(gt=0, le=86400)
    intervened: bool


class TrialDisposition(Contract):
    status: Literal["FAILED", "ABORTED", "MISSING", "EXCLUDED"]
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
    operator: Label
    recorded_at: AwareDatetime
    physical_run_ref: Label | None = None
    episode_manifest_id: str | None = Field(default=None, min_length=1, max_length=100)

    @model_validator(mode="after")
    def evidence_pair(self):
        if (self.physical_run_ref is None) != (self.episode_manifest_id is None):
            raise ValueError("physical_run_ref and episode_manifest_id must be supplied together")
        if self.status == "FAILED" and self.physical_run_ref is None:
            raise ValueError("FAILED dispositions require a physical run and episode manifest")
        return self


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
dispositions = Table(
    "picking_trial_dispositions",
    db.meta,
    Column("trial", String(64), primary_key=True),
    Column("study", String(80), index=True),
    Column("artifact", String(80), nullable=False),
    Column("cell", String(180)),
    Column("physical_run_ref", String(180)),
    UniqueConstraint("cell", "physical_run_ref"),
)
physical_run_claims = Table(
    "picking_physical_run_claims",
    db.meta,
    Column("cell", String(180), primary_key=True),
    Column("physical_run_ref", String(180), primary_key=True),
    Column("study", String(80), nullable=False),
    Column("trial", String(64), nullable=False),
)


def insert_once(conn, table, **values):
    dialect = sqlite if conn.dialect.name == "sqlite" else postgresql
    conn.execute(dialect.insert(table).values(**values).on_conflict_do_nothing())


def claim_physical_run(conn, *, cell, physical_run_ref, study_id, trial_id):
    """Atomically reserve a cell/run pair across observations and dispositions."""
    if physical_run_ref is None:
        return
    # Preserve conflicts with rows written before the shared claim table existed.
    legacy = conn.scalar(
        select(pairs.c.trial).where(
            pairs.c.cell == cell, pairs.c.physical_run_ref == physical_run_ref
        )
    ) or conn.scalar(
        select(dispositions.c.trial).where(
            dispositions.c.cell == cell,
            dispositions.c.physical_run_ref == physical_run_ref,
        )
    )
    if legacy is not None and legacy != trial_id:
        raise HTTPException(409, "Physical run already used in this cell")
    dialect = sqlite if conn.dialect.name == "sqlite" else postgresql
    conn.execute(
        dialect.insert(physical_run_claims)
        .values(
            cell=cell,
            physical_run_ref=physical_run_ref,
            study=study_id,
            trial=trial_id,
        )
        .on_conflict_do_nothing(index_elements=["cell", "physical_run_ref"])
    )
    owner = conn.execute(
        select(physical_run_claims.c.study, physical_run_claims.c.trial).where(
            physical_run_claims.c.cell == cell,
            physical_run_claims.c.physical_run_ref == physical_run_ref,
        )
    ).one()
    if owner.study != study_id or owner.trial != trial_id:
        raise HTTPException(409, "Physical run already used in this cell")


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
    terminal = dict(
        conn.execute(
            select(dispositions.c.trial, dispositions.c.artifact).where(dispositions.c.study == study_id)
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
            disposition = (
                db.get(conn, terminal[key], "pick_disposition")
                if key in terminal
                else None
            )
            trial = {
                "trial_id": key,
                "setup": c["setup"],
                "revision": study[role],
                "role": role,
                "probability": c[role + "_probability"],
                "observation": observation,
                "disposition": disposition,
            }
            group.append(trial)
        trials.extend(group)
        remaining = [t for t in group if t["observation"] is None and t["disposition"] is None]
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
    next_trial = max(choices)[-1] if choices else None
    gap_choice = next_trial
    decision = None
    if study.get("release_rule"):
        decision = study_release(study, trials)
        measurements = [t["observation"] for t in trials if t["observation"] is not None]
        decision["measured_costs"] = {
            field: {
                "reported": sum(obs.get(field) is not None for obs in measurements),
                "total": sum(obs[field] for obs in measurements) if measurements and
                all(obs.get(field) is not None for obs in measurements) else None,
            }
            for field in ("cycle_seconds", "reset_seconds", "operator_seconds", "inference_usd")
        }
        decision["observed_trials"] = len(measurements)
        decision["seconds_to_latest_measurement"] = (
            (max(datetime.fromisoformat(obs["measured_at"]) for obs in measurements)
             - datetime.fromisoformat(frozen)).total_seconds() if measurements else None
        )
        next_trial = None
        if decision["plan"]:
            setup = decision["plan"]["case_ids"][0]
            next_trial = next((choice[-1] for choice in choices if choice[-1]["setup"] == setup), None)
            if next_trial:
                next_trial["reason"] = "First trial on the shortest estimated path to a checklist decision"
            else:
                decision["plan"] = None
        arm = study.get("pilot_arm")
        if arm:
            seconds = sum(obs["cycle_seconds"] + obs["reset_seconds"] for obs in measurements)
            capped = (decision["completed_pairs"] >= arm["pair_cap"] or
                      (seconds >= arm["max_test_seconds"] and not any(c[0] for c in choices)))
            if capped or decision["state"] != "PENDING":
                next_trial = None
            elif any(c[0] for c in choices):
                next_trial = next(c[-1].copy() for c in choices if c[0])
                next_trial["reason"] = "Complete the matched pair"
            elif arm["strategy"] == "Checklist" and choices:
                next_trial = choices[0][-1].copy()
                next_trial["reason"] = "Next pair in the frozen operator checklist"
            elif arm["strategy"] == "Frozen gap" and gap_choice:
                next_trial = gap_choice.copy()
                next_trial["reason"] = "Complete the pair or test the largest frozen gap per minute"
            if (not next_trial or arm["strategy"] != "WorldOS" or
                    not decision["plan"] or decision["plan"]["case_ids"][0] != next_trial["setup"]):
                decision["plan"] = None
            decision["pilot_action"] = (
                "HOLD" if (capped or not next_trial) and decision["state"] == "PENDING" else decision["state"]
            )
    return {
        "release_decision": decision,
        "study": study,
        "frozen_at": frozen,
        "trials": trials,
        "next_trial": next_trial,
    }


@router.get("/studies")
def list_studies():
    with db.engine.connect() as conn:
        return [
            {"study_key": row.study_key, "artifact": row.artifact, "frozen_at": row.frozen_at,
             "release_template": bool(row.result.get("release_rule") and not row.result.get("pilot_arm")
                                      and row.result["release_rule"].get("allowed_regressed_pairs") is None)}
            for row in conn.execute(select(studies, db.records.c.result)
                                    .join(db.records, db.records.c.id == studies.c.artifact)
                                    .order_by(studies.c.frozen_at.desc()))
        ]


@router.post("/studies")
def freeze(req: Study):
    with db.engine.begin() as conn:
        return freeze_study(conn, req)


def freeze_study(conn, req, arm=None):
    payload = req.model_dump(exclude_none=True)
    if arm:
        payload["pilot_arm"] = arm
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
            "protocol_version": 3 if req.release_rule and req.release_rule.allowed_regressed_pairs is not None
            else 2 if req.release_rule else 1,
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
        # Serialize selection and observation writes for a budgeted study.
        conn.execute(update(studies).where(studies.c.artifact == study_id).values(artifact=studies.c.artifact))
        board = read_board(conn, study_id)
        trial = next((t for t in board["trials"] if t["trial_id"] == trial_id), None)
        if trial is None:
            raise HTTPException(404, "Unknown frozen trial")
        if trial["disposition"] is not None:
            raise HTTPException(409, "Trial already has a terminal disposition")
        pilot = board["study"].get("pilot_arm")
        promotion = (board["study"].get("release_rule") or {}).get("allowed_regressed_pairs") is not None
        if (pilot or promotion) and trial["observation"] is None:
            if pilot and req.reset_seconds is None:
                raise HTTPException(422, "Pilot timing requires measured reset seconds")
            if (board["next_trial"] or {}).get("trial_id") != trial_id:
                raise HTTPException(409, "This trial is outside the frozen experiment order or budget")
            prior_ids = [t["observation"]["observation_id"] for t in board["trials"] if t["observation"]]
            if prior_ids:
                last = conn.scalar(select(db.records.c.created_at).where(db.records.c.id.in_(prior_ids))
                                   .order_by(db.records.c.created_at.desc()).limit(1))
                if req.measured_at < (last if last.tzinfo else last.replace(tzinfo=UTC)):
                    raise HTTPException(422, "Measure the next trial after recording the previous trial")
        if (
            not datetime.fromisoformat(board["frozen_at"]) - timedelta(milliseconds=250)
            <= req.measured_at
            <= datetime.now(UTC) + timedelta(milliseconds=250)
        ):
            raise HTTPException(
                422, "Measurement must occur after freeze and before submission"
            )
        payload = req.model_dump(mode="json", exclude_none=True)
        if req.pick_succeeded is None:
            payload["pick_succeeded"] = None
        double = req.items_lifted >= 2
        outcome = (
            double if board["study"]["metric"] == "double_pick" else req.pick_succeeded
        )
        if outcome is None:
            raise HTTPException(422, "Report whether the physical pick succeeded")
        episode_binding = manifest_binding(
            conn,
            manifest_id=req.episode_manifest_id,
            physical_run_ref=req.physical_run_ref,
            site=board["study"].get("site"),
            task_family=board["study"].get("task_family"),
            policy_revision=trial["revision"],
            setup_id=trial["setup"],
            study_ref=study_id,
            trial_ref=trial_id,
        )
        claim_physical_run(
            conn,
            cell=board["study"]["cell"],
            physical_run_ref=req.physical_run_ref,
            study_id=study_id,
            trial_id=trial_id,
        )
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
                **episode_binding,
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


@router.post("/studies/{study_id}/trials/{trial_id}/disposition")
def record_disposition(study_id: str, trial_id: str, req: TrialDisposition):
    with db.engine.begin() as conn:
        conn.execute(update(studies).where(studies.c.artifact == study_id).values(artifact=studies.c.artifact))
        board = read_board(conn, study_id)
        trial = next((t for t in board["trials"] if t["trial_id"] == trial_id), None)
        if trial is None:
            raise HTTPException(404, "Unknown frozen trial")
        if trial["observation"] is not None:
            raise HTTPException(409, "Trial already has a physical measurement")
        if req.recorded_at < datetime.fromisoformat(board["frozen_at"]) - timedelta(milliseconds=250):
            raise HTTPException(422, "Disposition must be recorded after the study freeze")
        if req.recorded_at > datetime.now(UTC) + timedelta(milliseconds=250):
            raise HTTPException(422, "Disposition time must be before submission")

        pilot = board["study"].get("pilot_arm")
        promotion = (board["study"].get("release_rule") or {}).get("allowed_regressed_pairs") is not None
        if (pilot or promotion) and (board["next_trial"] or {}).get("trial_id") != trial_id:
            raise HTTPException(409, "This trial is outside the frozen experiment order or budget")

        payload = req.model_dump(mode="json", exclude_none=True)
        binding = {}
        if req.episode_manifest_id is not None:
            binding = manifest_binding(
                conn,
                manifest_id=req.episode_manifest_id,
                physical_run_ref=req.physical_run_ref,
                site=board["study"].get("site"),
                task_family=board["study"].get("task_family"),
                policy_revision=trial["revision"],
                setup_id=trial["setup"],
                study_ref=study_id,
                trial_ref=trial_id,
            )
        result = db.save(
            conn,
            "pick_disposition",
            "disposition_id",
            {"trial_id": trial_id, **payload},
            {**payload, "study_id": study_id, "trial_id": trial_id, **binding},
        )
        if trial["disposition"] is not None:
            if trial["disposition"]["disposition_id"] == result["disposition_id"]:
                return board
            raise HTTPException(409, "Trial already has a different terminal disposition")

        claim_physical_run(
            conn,
            cell=board["study"]["cell"],
            physical_run_ref=req.physical_run_ref,
            study_id=study_id,
            trial_id=trial_id,
        )

        insert_once(
            conn,
            dispositions,
            trial=trial_id,
            study=study_id,
            artifact=result["disposition_id"],
            cell=board["study"]["cell"],
            physical_run_ref=req.physical_run_ref,
        )
        if conn.scalar(select(dispositions.c.artifact).where(dispositions.c.trial == trial_id)) != result["disposition_id"]:
            raise HTTPException(409, "Trial already has a different terminal disposition")
        return read_board(conn, study_id)


@router.get("/reference")
def published_reference():
    return reference()


class Replication(Contract):
    study_key: Label


class PromotionIntent(Contract):
    objective: Literal["resolve_job_decision", "improve_field_support"]
    budget_pairs: int = Field(ge=1, le=5, strict=True)
    operator: Label
    panel_index: int | None = Field(default=None, ge=0, strict=True)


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


@router.get("/release-benchmark")
def historical_release_benchmark():
    return benchmark()

@router.post("/studies/{study_id}/decision")
def seal_decision(study_id: str):
    with db.engine.begin() as conn:
        board = read_board(conn, study_id)
        if board["release_decision"] is None:
            raise HTTPException(409, "Freeze a release rule in a new study first")
        evidence = {t["trial_id"]: t["observation"]["observation_id"]
                    for t in board["trials"] if t["observation"]}
        receipt = db.save(
            conn, "decision", "decision_id",
            {"study_id": study_id, "observations": evidence, "version": 1},
            {"study_id": study_id, "observations": evidence, "frozen_at": board["frozen_at"],
             "rule": board["study"]["release_rule"], "decision": board["release_decision"],
             **({"incumbent": board["study"]["incumbent"], "metric": board["study"]["metric"]}
                if "paired" in board["release_decision"] else {}),
             "candidate": board["study"]["candidate"], "cell": board["study"]["cell"]},
        )
        return decision_receipt(conn, receipt)


def decision_receipt(conn, receipt):
    sealed = conn.scalar(select(db.records.c.created_at).where(db.records.c.id == receipt["decision_id"]))
    if sealed.tzinfo is None:  # SQLite stores the UTC timestamp without its offset.
        sealed = sealed.replace(tzinfo=UTC)
    return {**receipt, "sealed_at": sealed.isoformat(),
            "decision_delay_seconds": (sealed - datetime.fromisoformat(receipt["frozen_at"])).total_seconds()}


@router.get("/decisions/{decision_id}")
def get_decision(decision_id: str):
    with db.engine.connect() as conn:
        return decision_receipt(conn, db.get(conn, decision_id, "decision"))


@router.get("/site-transfer")
def historical_site_transfer():
    return site_transfer()


@router.get("/promotion-replay")
def historical_promotion():
    return promotion_replay()


@router.post("/promotion-intent")
def promotion_intent(req: PromotionIntent):
    replay = promotion_replay()
    choices = replay["next_experiments"]
    if req.objective == "resolve_job_decision":
        if req.panel_index is None:
            raise HTTPException(422, "Choose a job panel for a decision experiment")
        candidate = next((item for item in choices["decision_candidates"]
                          if item["panel_index"] == req.panel_index), None)
        if candidate is None:
            raise HTTPException(422, "That job has no unresolved decision path at this budget")
    else:
        if req.panel_index is not None:
            raise HTTPException(422, "A support experiment has no job panel")
        candidate = choices["support_candidate"]
    with db.engine.begin() as conn:
        return db.save(
            conn,
            "promotion_intent",
            "intent_id",
            {**req.model_dump(), "replay_sha256": replay["sha256"]},
            {"objective": req.objective, "budget_pairs": req.budget_pairs,
             "operator": req.operator, "selected": candidate,
             "replay_sha256": replay["sha256"],
             "basis": "operator_selected_before_outcome_reveal"},
        )
