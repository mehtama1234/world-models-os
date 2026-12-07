"""Prospective three-arm physical pilot with a separate, randomly drawn field audit."""
import hashlib
import secrets
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, HTTPException
from pydantic import Field, model_validator
from sqlalchemy import Column, String, Table, select, update

from .. import db
from ..engines.release import candidate_failure
from ..engines.release_benchmark import STRATEGIES
from ..engines.pilot_sampling import ALGORITHM as PILOT_SAMPLE_ALGORITHM, sample_indices
from ..schemas import Contract
from .episodes import manifest_binding
from .picking import (
    Label, Measurement, Study, claim_physical_run, freeze_study, insert_once, pairs, read_board,
)

router = APIRouter(prefix="/picking/pilots")
DEFAULT_HOURS_REDUCTION_TARGET = 0.30
registry = Table(
    "picking_pilots", db.meta,
    Column("pilot_key", String(180), primary_key=True),
    Column("protocol", String(64), nullable=False),
    Column("artifact", String(80)),
)


class Batch(Contract):
    template_id: Label
    field_frame: list[Label] = Field(min_length=1, max_length=1000)
    sample_size: int | None = Field(default=None, ge=1, le=1000, strict=True)
    site: Label | None = None
    task_family: Label | None = None


class Protocol(Contract):
    pilot_key: Label
    site: Label | None = None
    task_family: Label | None = None
    agreement_ref: Label
    consent_record_ref: Label
    privacy_review_ref: Label
    retention_policy_ref: Label
    frame_source: Label
    max_field_failure_rate: float = Field(ge=0, lt=1)
    max_miss_rate: float = Field(ge=0, lt=1)
    pair_cap: int = Field(ge=1, le=24, strict=True)
    max_test_seconds_per_arm: float = Field(gt=0, le=86400 * 48)
    hours_reduction_target: float = Field(default=DEFAULT_HOURS_REDUCTION_TARGET, ge=0, lt=1)
    sample_size: int = Field(ge=1, le=1000, strict=True)
    batches: list[Batch] = Field(min_length=1, max_length=20)

    @model_validator(mode="after")
    def distinct(self):
        refs = [ref for batch in self.batches for ref in batch.field_frame]
        if len(refs) != len(set(refs)):
            raise ValueError("Field opportunities must be distinct across the pilot")
        if len({b.template_id for b in self.batches}) != len(self.batches):
            raise ValueError("Each batch needs its own frozen job template")
        if any(len(b.field_frame) < (b.sample_size or self.sample_size) for b in self.batches):
            raise ValueError("Field sample exceeds its frame")
        return self


@router.post("")
def start(req: Protocol):
    spec = req.model_dump()
    signature = db.digest(spec)
    legacy_signature = None
    if req.hours_reduction_target == DEFAULT_HOURS_REDUCTION_TARGET:
        legacy_signature = db.digest({key: value for key, value in spec.items() if key != "hours_reduction_target"})
    with db.engine.begin() as conn:
        insert_once(conn, registry, pilot_key=req.pilot_key, protocol=signature)
        saved = conn.execute(select(registry).where(registry.c.pilot_key == req.pilot_key)
                             .with_for_update()).mappings().one()
        if saved["protocol"] != signature and saved["protocol"] != legacy_signature:
            raise HTTPException(409, "Pilot key already has a different frozen protocol")
        if saved["artifact"]:
            return db.get(conn, saved["artifact"], "pilot")
        sample_seed = secrets.token_hex(32)
        rng = secrets.SystemRandom()
        jobs = []
        sampling_draws = []
        scope = None
        for batch_index, batch in enumerate(req.batches):
            sample_size = batch.sample_size or req.sample_size
            batch_site = batch.site or req.site
            batch_task_family = batch.task_family or req.task_family
            source = db.get(conn, batch.template_id, "picking")
            rule = source.get("release_rule")
            if rule and rule.get("allowed_regressed_pairs") is not None:
                raise HTTPException(422, "A paired promotion requires matched field outcomes for both revisions")
            if not rule or source.get("pilot_arm") or req.pair_cap > len(source["conditions"]):
                raise HTTPException(422, "Choose a release study with enough pairs for the cap")
            common = [source[k] for k in ("cell", "gripper", "metric", "candidate", "incumbent")]
            common.extend(rule[k] for k in ("miss_cost", "unnecessary_hold_cost"))
            if scope is not None and common != scope:
                raise HTTPException(422, "Batches must share policies, cell, metric, gripper and loss costs")
            scope = common
            arms = {}
            for strategy in rng.sample(STRATEGIES, len(STRATEGIES)):
                fields = {k: source[k] for k in Study.model_fields if k in source}
                if batch_site is not None:
                    fields["site"] = batch_site
                if batch_task_family is not None:
                    fields["task_family"] = batch_task_family
                fields["study_key"] = "pilot-" + db.digest([signature, batch.template_id, strategy])
                arm = freeze_study(conn, Study(**fields), {
                    "strategy": strategy, "pair_cap": req.pair_cap, "pilot_key": req.pilot_key,
                    "max_test_seconds": req.max_test_seconds_per_arm,
                    "template_id": batch.template_id,
                })
                arms[strategy] = arm["study"]["study_id"]
            selected_indices = sample_indices(sample_seed, signature, batch_index, batch.field_frame, sample_size)
            sampling_draws.append({"batch_index": batch_index, "frame_sha256": db.digest(batch.field_frame),
                                   "frame_size": len(batch.field_frame), "sample_size": sample_size,
                                   "selected_indices": selected_indices})
            jobs.append({"template_id": batch.template_id, "job": source["study_key"],
                         "arms": arms, "suggested_arm_order": list(arms),
                         "sample": [batch.field_frame[i] for i in selected_indices],
                         "sample_size": sample_size,
                         "site": batch_site, "task_family": batch_task_family,
                         "frame_size": len(batch.field_frame)})
        frozen = db.save(conn, "pilot", "pilot_id", spec, {
            "protocol": spec, "jobs": jobs,
            "sampling": {
                "algorithm": PILOT_SAMPLE_ALGORITHM, "seed_hex": sample_seed,
                "seed_sha256": hashlib.sha256(bytes.fromhex(sample_seed)).hexdigest(),
                "source": "python-secrets-token-hex-32",
                "randomness_source_independently_verified": False,
                "frame_completeness_verified": False, "draws": sampling_draws,
                "claim_boundary": "The disclosed seed reproduces the saved draw; its origin and frame completeness or protection against selection manipulation are not independently verified.",
            },
            "cell": scope[0], "metric": scope[2],
            "candidate": scope[3], "incumbent": scope[4],
            "miss_cost": scope[5], "unnecessary_hold_cost": scope[6],
            "data_handling": {
                "consent_status": "OPERATOR_REPORTED_UNVERIFIED",
                "consent_record_ref": req.consent_record_ref,
                "privacy_review_ref": req.privacy_review_ref,
                "retention_policy_ref": req.retention_policy_ref,
                "stored_scope": "Run identifiers and operator-reported scalar measurements; raw media is not accepted.",
                "retention_enforced_by_worldos": False,
            },
            "hours_reduction_target": req.hours_reduction_target, "version": 2,
            "frozen_at": datetime.now(UTC).isoformat(),
        })
        pid = frozen["pilot_id"]
        for batch in req.batches:
            for ref in batch.field_frame:
                key = db.digest([pid, ref])
                # A reservation points to the frozen protocol until its measurement is sealed.
                claim_physical_run(
                    conn,
                    cell=scope[0],
                    physical_run_ref=ref,
                    study_id=pid,
                    trial_id=key,
                )
                insert_once(conn, pairs, trial=key, study=pid, artifact=pid, cell=scope[0], physical_run_ref=ref)
                if conn.scalar(select(pairs.c.trial).where(pairs.c.trial == key)) is None:
                    raise HTTPException(409, "Field opportunity already reserved or used for testing")
        conn.execute(update(registry).where(registry.c.pilot_key == req.pilot_key).values(artifact=pid))
        return frozen


@router.get("")
def list_pilots():
    with db.engine.connect() as conn:
        return list(conn.execute(select(registry.c.pilot_key, registry.c.artifact)
                                 .order_by(registry.c.pilot_key)).mappings())


def arm_result(conn, study_id):
    board = read_board(conn, study_id)
    decision = board["release_decision"]
    result = {"study_id": study_id, "action": decision["pilot_action"],
              "pairs": decision["completed_pairs"], "costs": decision["measured_costs"],
              "decision_delay_seconds": None}
    ids = [t["observation"]["observation_id"] for t in board["trials"] if t["observation"]]
    if ids and result["action"] != "PENDING":
        last = conn.scalar(select(db.records.c.created_at).where(db.records.c.id.in_(ids))
                           .order_by(db.records.c.created_at.desc()).limit(1))
        if last.tzinfo is None:
            last = last.replace(tzinfo=UTC)
        result["decision_delay_seconds"] = (last - datetime.fromisoformat(board["frozen_at"])).total_seconds()
    result["observations"] = ids
    times = result["costs"]
    result["time_overrun"] = (times["cycle_seconds"]["total"] + times["reset_seconds"]["total"]
                              > board["study"]["pilot_arm"]["max_test_seconds"]) if ids else False
    return result


def report(conn, pilot):
    pid = pilot["pilot_id"]
    spec = pilot["protocol"]
    audits = dict(conn.execute(select(pairs.c.physical_run_ref, pairs.c.artifact)
                               .where(pairs.c.study == pid, pairs.c.artifact != pid)).all())
    jobs = []
    for job in pilot["jobs"]:
        arms = {name: arm_result(conn, sid) for name, sid in job["arms"].items()}
        readings = {ref: db.get(conn, audits[ref], "field_obs") for ref in job["sample"] if ref in audits}
        n = len(readings)
        failed = sum(r["failed"] for r in readings.values())
        population = job["frame_size"]
        lower, upper = failed / population, (failed + population - n) / population
        # Missing sample outcomes can be informative. Publish the sample mean only after full return.
        complete = n == len(job["sample"])
        truth = "UNKNOWN"
        if complete:
            if lower > spec["max_field_failure_rate"]:
                truth = "HOLD"
            elif upper <= spec["max_field_failure_rate"]:
                truth = "RELEASE"
        jobs.append({**job, "results": arms, "audit": {
            "observations": readings, "failures": failed, "received": n,
            "estimated_field_rate": failed / n if complete else None,
            "field_rate_bounds": [lower, upper], "verdict": truth,
        }})
    ready = sum(j["audit"]["verdict"] == "RELEASE" for j in jobs)
    bad = sum(j["audit"]["verdict"] == "HOLD" for j in jobs)
    finished = all(r["action"] != "PENDING" for j in jobs for r in j["results"].values())
    adjudicated = ready + bad == len(jobs) and finished
    scores = {}
    for name in STRATEGIES:
        states = [j["results"][name] for j in jobs]
        totals = {}
        for field in ("cycle_seconds", "reset_seconds", "operator_seconds", "inference_usd"):
            values = [s["costs"][field]["total"] for s in states]
            totals[field] = sum(values) if finished and None not in values else None
        missed = sum(j["audit"]["verdict"] == "HOLD" and j["results"][name]["action"] == "RELEASE" for j in jobs)
        held = sum(j["audit"]["verdict"] == "RELEASE" and j["results"][name]["action"] == "HOLD" for j in jobs)
        hours = None
        if totals["cycle_seconds"] is not None and totals["reset_seconds"] is not None:
            hours = (totals["cycle_seconds"] + totals["reset_seconds"]) / 3600
        scores[name] = {"physical_hours": hours, **totals, "pairs": sum(s["pairs"] for s in states),
                        "misses": missed if adjudicated else None, "miss_denominator": bad,
                        "unnecessary_holds": held if adjudicated else None, "hold_denominator": ready,
                        "unnecessary_hold_rate": held / ready if adjudicated and ready else None,
                        "miss_rate": missed / bad if adjudicated and bad else None,
                        "loss": missed * pilot["miss_cost"] + held * pilot["unnecessary_hold_cost"] if adjudicated else None}
    world = scores["WorldOS"]
    # A pooled miss rate can conceal a failing site/task family. Keep the
    # denominators and eligibility decision visible for every frozen stratum.
    strata = {}
    for job in jobs:
        key = (job.get("site") or pilot["protocol"].get("site") or "UNKNOWN_SITE",
               job.get("task_family") or pilot["protocol"].get("task_family") or "UNKNOWN_TASK_FAMILY")
        strata.setdefault(key, []).append(job)
    stratum_scores = {}
    for key, rows in sorted(strata.items()):
        stratum_bad = sum(row["audit"]["verdict"] == "HOLD" for row in rows)
        stratum_ready = sum(row["audit"]["verdict"] == "RELEASE" for row in rows)
        stratum_complete = finished and stratum_bad + stratum_ready == len(rows)
        arms = {}
        for strategy in STRATEGIES:
            misses = sum(row["audit"]["verdict"] == "HOLD" and
                         row["results"][strategy]["action"] == "RELEASE" for row in rows)
            rate = misses / stratum_bad if stratum_complete and stratum_bad else None
            arms[strategy] = {"misses": misses if stratum_complete else None,
                              "miss_denominator": stratum_bad,
                              "miss_rate": rate,
                              "within_miss_tolerance": rate <= spec["max_miss_rate"] if rate is not None else None}
        stratum_scores[key] = {"site": key[0], "task_family": key[1], "jobs": len(rows),
                               "bad_jobs": stratum_bad, "arms": arms}
    baselines = {}
    for name in ("Checklist", "Frozen gap"):
        baseline = scores[name]
        reduction = None
        if baseline["physical_hours"] and world["physical_hours"] is not None:
            reduction = 1 - world["physical_hours"] / baseline["physical_hours"]
        world_within_tolerance = (
            world["miss_rate"] <= spec["max_miss_rate"] if world["miss_rate"] is not None else None
        )
        baseline_within_tolerance = (
            baseline["miss_rate"] <= spec["max_miss_rate"] if baseline["miss_rate"] is not None else None
        )
        per_stratum = []
        for stratum in stratum_scores.values():
            world_arm = stratum["arms"]["WorldOS"]
            baseline_arm = stratum["arms"][name]
            world_ok = world_arm["within_miss_tolerance"]
            baseline_ok = baseline_arm["within_miss_tolerance"]
            per_stratum.append({"site": stratum["site"], "task_family": stratum["task_family"],
                                "jobs": stratum["jobs"], "bad_jobs": stratum["bad_jobs"],
                                "worldos_misses": world_arm["misses"],
                                "worldos_miss_denominator": world_arm["miss_denominator"],
                                "worldos_miss_rate": world_arm["miss_rate"],
                                "baseline_misses": baseline_arm["misses"],
                                "baseline_miss_denominator": baseline_arm["miss_denominator"],
                                "baseline_miss_rate": baseline_arm["miss_rate"],
                                "eligible": None if world_ok is None or baseline_ok is None else world_ok and baseline_ok})
        stratum_eligibility = [row["eligible"] for row in per_stratum]
        strata_eligible = (False if False in stratum_eligibility else
                           None if any(value is None for value in stratum_eligibility) else True)
        pooled_eligible = (None if world_within_tolerance is None or baseline_within_tolerance is None
                           else world_within_tolerance and baseline_within_tolerance)
        eligible = False if pooled_eligible is False or strata_eligible is False else (
            None if pooled_eligible is None or strata_eligible is None else True)
        baselines[name] = {
            "hours_reduction": reduction,
            "worldos_within_miss_tolerance": world_within_tolerance,
            "baseline_within_miss_tolerance": baseline_within_tolerance,
            "strata": per_stratum,
            "eligible": eligible,
        }
    # Keep the original field for existing clients; it is explicitly the Checklist comparison.
    savings = baselines["Checklist"]["hours_reduction"]
    status = "INSUFFICIENT_EVIDENCE"
    comparisons_complete = (
        ready
        and world["miss_rate"] is not None
        and all(value["hours_reduction"] is not None for value in baselines.values())
        and all(value["baseline_within_miss_tolerance"] is not None for value in baselines.values())
        and all(value["eligible"] is not None for value in baselines.values())
    )
    if comparisons_complete:
        within_budget = all(not r["time_overrun"] for j in jobs for r in j["results"].values())
        meets_target = all(
            value["eligible"] and value["hours_reduction"] + 1e-12 >= pilot["hours_reduction_target"]
            for value in baselines.values()
        )
        status = "MET_IN_PILOT" if within_budget and meets_target else "NOT_MET_IN_PILOT"
    output = {"pilot": pilot, "jobs": jobs, "collection_complete": finished,
              "scores": scores, "hours_reduction": savings,
              "baseline_comparisons": baselines, "target_status": status}
    return {**output, "sha256": db.digest(output)}


@router.get("/{pilot_id}")
def read(pilot_id: str):
    with db.engine.connect() as conn:
        return report(conn, db.get(conn, pilot_id, "pilot"))


@router.post("/{pilot_id}/field")
def field(pilot_id: str, req: Measurement):
    with db.engine.begin() as conn:
        pilot = db.get(conn, pilot_id, "pilot")
        ref = req.physical_run_ref
        job = next((job for job in pilot["jobs"] if ref in job["sample"]), None)
        if job is None:
            raise HTTPException(422, "This opportunity was not drawn in the frozen field sample")
        if not datetime.fromisoformat(pilot["frozen_at"]) - timedelta(milliseconds=250) <= req.measured_at <= datetime.now(UTC) + timedelta(milliseconds=250):
            raise HTTPException(422, "Field observation time is outside the pilot window")
        if pilot["metric"] == "pick_success" and req.pick_succeeded is None:
            raise HTTPException(422, "Record the physical pick outcome")
        if not report(conn, pilot)["collection_complete"]:
            raise HTTPException(409, "Finish the comparison arms before revealing field outcomes")
        key = db.digest([pilot_id, ref])
        claim_physical_run(
            conn,
            cell=pilot["cell"],
            physical_run_ref=ref,
            study_id=pilot_id,
            trial_id=key,
        )
        payload = req.model_dump(mode="json", exclude_none=True)
        episode_binding = manifest_binding(
            conn,
            manifest_id=req.episode_manifest_id,
            physical_run_ref=ref,
            site=job.get("site", pilot["protocol"].get("site")),
            task_family=job.get("task_family", pilot["protocol"].get("task_family")),
            policy_revision=pilot["candidate"],
            study_ref=pilot_id,
            trial_ref=ref,
        )
        obs = db.save(conn, "field_obs", "observation_id", {"pilot_id": pilot_id, **payload},
                      {**payload, "pilot_id": pilot_id, "candidate": pilot["candidate"],
                       "failed": candidate_failure(pilot["metric"], payload),
                       "basis": "operator_reported_random_field_sample", **episode_binding})
        conn.execute(update(pairs).where(pairs.c.trial == key, pairs.c.artifact == pilot_id)
                     .values(artifact=obs["observation_id"]))
        if conn.scalar(select(pairs.c.artifact).where(pairs.c.trial == key)) != obs["observation_id"]:
            raise HTTPException(409, "Field outcome is already sealed")
        return report(conn, pilot)


@router.post("/{pilot_id}/receipts")
def seal(pilot_id: str):
    with db.engine.begin() as conn:
        result = report(conn, db.get(conn, pilot_id, "pilot"))
        return db.save(conn, "pilot_report", "receipt_id", {"report": result["sha256"]}, result)


@router.get("/{pilot_id}/receipts/{receipt_id}")
def receipt(pilot_id: str, receipt_id: str):
    with db.engine.connect() as conn:
        result = db.get(conn, receipt_id, "pilot_report")
        if result["pilot"]["pilot_id"] != pilot_id:
            raise HTTPException(404, "Receipt belongs to a different pilot")
        return result
