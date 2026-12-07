from .. import responses as out
import hashlib
import json
from typing import Literal
from fastapi import APIRouter, Query, HTTPException
from pydantic import BaseModel, Field, FiniteFloat, model_validator
from sqlalchemy import select
from .. import db
from ..config import LEDGER
from .sim import workers

router = APIRouter()
ECONOMICS_METHODS = {"video_diffusion", "flow_map", "fast_wam", "latent_jepa"}
LIMITS = {
    "A": {"sample_support", "boundary_constraint"},
    "B": {"waiting_or_movement", "incentive_or_proxy_gap", "feedback_or_delay"},
    "C": {"information", "incentive_or_proxy_gap"},
    "D": {"incentive_or_proxy_gap"},
}


class ComputeMethodInput(BaseModel):
    method: Literal["video_diffusion", "flow_map", "fast_wam", "latent_jepa"]
    evaluations: int = Field(ge=1, le=1000)
    compute_ms_per_evaluation: FiniteFloat = Field(ge=0, le=60000)
    memory_traffic_mb_per_evaluation: FiniteFloat = Field(ge=0, le=1_000_000)
    peak_memory_mb_at_batch: FiniteFloat | None = Field(default=None, ge=0, le=10_000_000)
    basis: Literal["illustrative", "target_measurement"] = "illustrative"
    source_ref: str | None = Field(default=None, min_length=1, max_length=1000)
    source_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def measured_inputs_need_a_pinned_reference(self):
        if (self.source_ref is None) != (self.source_sha256 is None):
            raise ValueError("source_ref and source_sha256 must be supplied together")
        if self.basis == "target_measurement" and self.source_ref is None:
            raise ValueError("target measurements require a source reference and SHA-256")
        return self


class ComputeBudgetInput(BaseModel):
    comparison_unit: Literal["model_decision", "generated_clip"]
    hourly_price_usd: FiniteFloat = Field(ge=0, le=10000)
    utilization: FiniteFloat = Field(gt=0, le=1)
    batch_size: int = Field(ge=1, le=128)
    memory_bandwidth_mb_per_ms: FiniteFloat = Field(gt=0, le=100_000)
    queue_delay_ms: FiniteFloat = Field(ge=0, le=1_000_000)
    overhead_ms: FiniteFloat = Field(ge=0, le=60_000)
    gpu_memory_limit_mb: FiniteFloat | None = Field(default=None, gt=0, le=10_000_000)
    methods: list[ComputeMethodInput] = Field(min_length=4, max_length=4)

    @model_validator(mode="after")
    def include_each_method_once(self):
        methods = [item.method for item in self.methods]
        if set(methods) != ECONOMICS_METHODS or len(set(methods)) != len(ECONOMICS_METHODS):
            raise ValueError("methods must include video_diffusion, flow_map, fast_wam, and latent_jepa exactly once")
        return self


@router.get("/health")
def health() -> out.Health:
    with db.engine.connect() as conn:
        conn.exec_driver_sql("SELECT 1")
    return {
        "status": "ok",
        "database": db.engine.dialect.name,
        "limits": {p: sorted(v) for p, v in LIMITS.items()},
        "adapter_registry": [
            {"name": n, "revision": a.revision, "operations": sorted(a.operations)}
            for n, a in workers.items()
        ],
    }


@router.get("/papers")
def papers(
    theme: str = "",
    fundamental_limit: str = "",
    institution_type: str = "",
    q: str = "",
    limit: int = Query(100, ge=1, le=200),
) -> out.Catalog:
    raw = LEDGER.read_bytes()
    ledger = json.loads(raw)
    rows = [
        p
        for p in ledger["papers"]
        if theme.casefold() in p["theme"].casefold()
        and (not fundamental_limit or p["fundamental_limit"] == fundamental_limit)
        and (not institution_type or institution_type == p["institution_type"])
        and q.casefold() in " ".join((p["title"], p["theme"], p["paper_id"])).casefold()
    ]
    return {
        **ledger,
        "sha256": hashlib.sha256(raw).hexdigest(),
        "papers": rows[:limit],
        "total": len(rows),
    }


@router.get("/economics")
def economics(
    hourly: float = Query(3, ge=0, le=100),
    utilization: float = Query(0.7, gt=0, le=1),
    batch: int = Query(1, ge=1, le=32),
    bandwidth: float = Query(80, ge=1, le=500),
    candidates: int = Query(8, ge=1, le=100),
    horizon: int = Query(5, ge=1, le=50),
) -> out.Budget:
    profiles = [
        ("Video diffusion", 50, 16, 1000, 512),
        ("Flow Map", 2, 22, 1200, 384),
        ("Fast-WAM", 1, 178, 300, 128),
        ("Latent JEPA", candidates * horizon, 2, 100, 64),
    ]
    rows = []
    for name, nfe, compute, traffic, kv in profiles:
        service = 4 + nfe * max(compute, traffic * batch / bandwidth)
        rows.append(
            {
                "method": name,
                "nfe_steps": nfe,
                "kv_cache_mb": kv * batch,
                "service_ms": service,
                "cost_per_1000": 1000
                * service
                * hourly
                / (3600000 * utilization * batch),
                "compute_ms": compute,
                "traffic_mb": traffic,
            }
        )
    return {
        "basis": "Illustrative GPU budget per clip or decision",
        "unit": "USD",
        "rows": rows,
        "hourly": hourly,
        "utilization": utilization,
        "batch": batch,
        "bandwidth": bandwidth,
    }


@router.post("/economics/compare")
def compare_compute_budget(req: ComputeBudgetInput) -> out.ComputeBudgetComparison:
    rows = []
    for item in req.methods:
        compute_bound = item.compute_ms_per_evaluation
        bandwidth_bound = (item.memory_traffic_mb_per_evaluation * req.batch_size) / req.memory_bandwidth_mb_per_ms
        service = req.overhead_ms + item.evaluations * max(compute_bound, bandwidth_bound)
        response = service + req.queue_delay_ms
        memory_feasible = (None if req.gpu_memory_limit_mb is None or item.peak_memory_mb_at_batch is None
            else item.peak_memory_mb_at_batch <= req.gpu_memory_limit_mb)
        estimated_cost = None if memory_feasible is False else (
            1000 * service * req.hourly_price_usd
            / (3_600_000 * req.utilization * req.batch_size)
        )
        rows.append({
            "method": item.method,
            "evaluations": item.evaluations,
            "compute_ms_per_evaluation": item.compute_ms_per_evaluation,
            "memory_traffic_mb_per_evaluation": item.memory_traffic_mb_per_evaluation,
            "peak_memory_mb_at_batch": item.peak_memory_mb_at_batch,
            "compute_bound_ms": compute_bound,
            "bandwidth_bound_ms": bandwidth_bound,
            "service_ms": service,
            "modeled_response_ms": response,
            "estimated_usd_per_1000_units": estimated_cost,
            "memory_feasible": memory_feasible,
            "input_basis": "ILLUSTRATIVE_SCENARIO" if item.basis == "illustrative" else "CALLER_SUPPLIED_UNVERIFIED",
            "source_ref": item.source_ref,
            "source_sha256": item.source_sha256,
        })
    return {
        "decision": "SCENARIO_ONLY",
        "assertions_authenticated": False,
        "comparison_unit": req.comparison_unit,
        "hourly_price_usd": req.hourly_price_usd,
        "utilization": req.utilization,
        "batch_size": req.batch_size,
        "memory_bandwidth_mb_per_ms": req.memory_bandwidth_mb_per_ms,
        "queue_delay_ms": req.queue_delay_ms,
        "overhead_ms": req.overhead_ms,
        "gpu_memory_limit_mb": req.gpu_memory_limit_mb,
        "basis": "Operator-supplied scenario only. The model uses the larger of compute and memory-bandwidth time per evaluation; queue delay affects response latency but not GPU cost. Estimates omit non-GPU charges and do not verify source references.",
        "rows": rows,
    }


@router.get("/artifacts/{artifact_id}")
def artifact(artifact_id: str):
    with db.engine.connect() as conn:
        row = (
            conn.execute(select(db.records).where(db.records.c.id == artifact_id))
            .mappings()
            .first()
        )
        if row is None:
            raise HTTPException(404, "Unknown artifact")
        return dict(row)
