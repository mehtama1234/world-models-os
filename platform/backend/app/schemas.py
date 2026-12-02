from typing import Annotated, Literal
from pydantic import BaseModel, ConfigDict, Field, JsonValue


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


Name = Annotated[str, Field(min_length=1, max_length=120)]
Small = Annotated[float, Field(ge=-10000, le=10000)]
Point = tuple[Small, Small, Annotated[float, Field(ge=3, le=6)]]


class World(Contract):
    name: Name
    points: list[Point] = Field(default_factory=list, max_length=160)
    latent: list[Small] = Field(default_factory=list, max_length=256)
    symbolic_state: dict[str, JsonValue] = Field(default_factory=dict)


class Sim(Contract):
    world_name: Name = "intersection-360-orbit"
    world_id: Name | None = None
    adapter: Name = "Hybrid_3D_WAM"
    n_points: int = Field(40, ge=2, le=160)
    n_frames: int = Field(36, ge=2, le=90)
    forcing_mode: Literal["teacher_forcing", "self_forcing"] = "self_forcing"
    noise_2d_px: float = Field(1.4, ge=0, le=10)
    noise_3d_m: float = Field(0.01, ge=0, le=0.1)
    horizon_steps: int = Field(50, ge=1, le=150)
    yaw_deg: float = Field(360, ge=1, le=720)
    seed: int = Field(62804, ge=0, le=2**32 - 1)
    friction: float = Field(0.45, ge=0.2, le=1.5)
    stress: float = Field(0, ge=0, le=1)


class State(Contract):
    position: Small = 0.25
    velocity: Small = 0.4


class Wam(Contract):
    session_id: Name
    adapter: Name = "Hybrid_3D_WAM"
    mode: Literal["fast_direct_wam", "slow_imagine_wam", "nominal_vla"] = (
        "fast_direct_wam"
    )
    state: State = Field(default_factory=State)
    target_position: Small = 1
    true_gain: float = Field(0.45, ge=0.2, le=1.5)
    true_drag: float = Field(0.78, ge=0.1, le=1)
    inject_ood_hallucination: bool = False
    p_max: float = Field(4, ge=0.1, le=100)
    u_max: float = Field(0.5, ge=0.05, le=5)
    heartbeat_ms: float = Field(0, ge=0, le=60000)


class Model(Contract):
    name: Name
    code: str = Field(min_length=1, max_length=8000)
    invariants: list[Annotated[str, Field(max_length=600)]] = Field(
        min_length=1, max_length=12
    )
    initial_state: dict[str, JsonValue]


class Plan(Contract):
    model_id: Name
    plan: list[dict[str, JsonValue]] = Field(min_length=1, max_length=64)
    initial_state: dict[str, JsonValue] | None = None


class Observation(Contract):
    run_id: Name
    step: int = Field(ge=1, le=64)
    observed_state: dict[str, JsonValue]


class Bench(Contract):
    suite_id: Literal["core_4axis_v1"] = "core_4axis_v1"
    adapters: list[Name] | None = Field(None, min_length=1, max_length=20)


class Remediation(Contract):
    run_id: Name
    adapter: Name
    axis: Literal[
        "control_purity",
        "physics_conservation",
        "loop_closure_score",
        "closed_loop_utility",
    ]
