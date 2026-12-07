from pydantic import BaseModel, JsonValue, FiniteFloat
from typing import Literal
from .engines.adapters import RolloutOutput
from .schemas import Model, State, World


class Artifact(BaseModel):
    sha256: str
    review_status: str
    claims_allowed: bool


class WorldResult(World, Artifact):
    world_id: str


class Simulation(RolloutOutput, Artifact):
    job_id: str
    adapter_revision: str


class Verifier(BaseModel):
    ood_log_likelihood: float | None
    ood_alert: bool
    estimated_gain: float
    sample_sequence: int


class Tick(Artifact):
    tick_id: str
    session_id: str
    sequence: int
    adapter_revision: str
    latency_ms: float
    latency_window: list[float]
    kv_cache_mb: int
    nfe_steps: int
    p99_latency_ms: float
    latency_basis: str
    sla_ok: bool
    safety_state: str
    shield_reason: str
    shield_intervened: bool
    proposed_action: float
    applied_action: float
    proposed_state: State
    next_state: State
    proposed_margin: float
    applied_margin: float
    p_max: float
    u_max: float
    estimated_gain: float
    positions: list[float]
    healthy_ticks: int
    async_verifier: Verifier


class Template(Model):
    description: str
    plan: list[dict[str, JsonValue]]


class SavedModel(Model, Artifact):
    model_id: str


class Change(BaseModel):
    path: str
    operation: str
    predicted: JsonValue
    observed: JsonValue


class Trace(BaseModel):
    step: int
    action: dict[str, JsonValue]
    state: dict[str, JsonValue]
    ok: bool
    violations: list[str]
    diff: list[Change]


class SandboxRun(Artifact):
    run_id: str
    model_id: str
    initial_state: dict[str, JsonValue]
    safe_to_execute: bool
    first_violation_step: int | None
    violated_invariants: list[str]
    trace: list[Trace]


class Counterexample(Artifact):
    case_id: str
    model_id: str
    diff: list[Change]
    regression: dict[str, JsonValue]


class Case(BaseModel):
    axis: str
    command: str
    case_index: int
    observed: float
    case_passed: bool
    score: float
    threshold: float


class Result(BaseModel):
    adapter: str
    revision: str
    visual_proxy: float
    control_purity: float
    physics_conservation: float
    loop_closure_score: float
    closed_loop_utility: float
    certified: bool
    traces: list[Case]


class Report(Artifact):
    run_id: str
    results: list[Result]
    proxy_inversion_detected: bool
    proxy_selection_utility_loss_pts: float
    suite_id: str
    evidence: str


class Chain(Artifact):
    chain_id: str
    source_run_id: str
    case: Case
    sim_job_id: str
    tick_id: str
    model_id: str
    unshielded_run_id: str
    shielded_run_id: str
    proposed_margin: float
    applied_margin: float
    safety_state: str
    seed: int
    passed: bool


class Worker(BaseModel):
    name: str
    revision: str
    operations: list[str]


class Health(BaseModel):
    status: str
    database: str
    limits: dict[str, list[str]]
    adapter_registry: list[Worker]


class Paper(BaseModel):
    paper_id: str
    title: str
    year: int
    institution_type: str
    theme: str
    subtheme: str
    fundamental_limit: str
    what_changed: str
    measured_delta: str
    where_it_breaks: str
    source_path: str
    source_sha256: str


class Catalog(Artifact):
    schema_version: str
    repo: str
    total: int
    papers: list[Paper]


class BudgetRow(BaseModel):
    method: str
    nfe_steps: int
    kv_cache_mb: int
    service_ms: float
    cost_per_1000: float
    compute_ms: float
    traffic_mb: float


class Budget(BaseModel):
    basis: str
    unit: str
    hourly: float
    utilization: float
    batch: int
    bandwidth: float
    rows: list[BudgetRow]


class ComputeBudgetRow(BaseModel):
    method: Literal["video_diffusion", "flow_map", "fast_wam", "latent_jepa"]
    evaluations: int
    compute_ms_per_evaluation: FiniteFloat
    memory_traffic_mb_per_evaluation: FiniteFloat
    peak_memory_mb_at_batch: FiniteFloat | None
    compute_bound_ms: FiniteFloat
    bandwidth_bound_ms: FiniteFloat
    service_ms: FiniteFloat
    modeled_response_ms: FiniteFloat
    estimated_usd_per_1000_units: FiniteFloat | None
    memory_feasible: bool | None
    input_basis: Literal["ILLUSTRATIVE_SCENARIO", "CALLER_SUPPLIED_UNVERIFIED"]
    source_ref: str | None
    source_sha256: str | None


class ComputeBudgetComparison(BaseModel):
    decision: Literal["SCENARIO_ONLY"]
    assertions_authenticated: bool
    comparison_unit: Literal["model_decision", "generated_clip"]
    hourly_price_usd: FiniteFloat
    utilization: FiniteFloat
    batch_size: int
    memory_bandwidth_mb_per_ms: FiniteFloat
    queue_delay_ms: FiniteFloat
    overhead_ms: FiniteFloat
    gpu_memory_limit_mb: FiniteFloat | None
    basis: str
    rows: list[ComputeBudgetRow]
