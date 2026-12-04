import math
import time
from fastapi import HTTPException
from .adapters import dispatch

NOMINAL = "NOMINAL_FAST_WAM"
WARNING = "ASYNC_OOD_WARNING"
OVERRIDE = "AA203_INVARIANT_OVERRIDE"
STOP = "SAFE_STOP_RECOVERY"


def likelihood(x):
    sigma = 0.35
    density = sum(math.exp(-0.5 * ((x - m) / sigma) ** 2) for m in (-2, 2)) / (
        2 * sigma * math.sqrt(2 * math.pi)
    )
    return math.log(max(density, 1e-30))


def margin(state, p_max, u_max):
    p, v = state["position"], state["velocity"]
    end = p + math.copysign(v * v / (2 * u_max), v)
    return p_max - max(abs(p), abs(end))


def step(req, registry, previous=None, verifier=None):
    previous = previous or {}
    old = previous.get("safety_state", NOMINAL)
    estimate = previous.get("estimated_gain", 1.0)
    pos, vel = req.state.position, req.state.velocity
    history = (previous.get("positions", []) + [pos])[-4:]
    obs = history[0] if req.mode == "slow_imagine_wam" else pos
    inputs = {**req.model_dump(), "estimated_gain": estimate, "observed_position": obs}
    started = time.monotonic()
    fault = False
    try:
        action, revision = dispatch(registry, req.adapter, "action", inputs)
        latency = (
            max(action["latency_ms"], (time.monotonic() - started) * 1000)
            if revision != "zero-gpu-v1"
            else action["latency_ms"]
        )
    except HTTPException as exc:
        if exc.status_code not in {502, 503}:
            raise
        revision = registry[req.adapter].revision
        latency = (time.monotonic() - started) * 1000
        action, fault = {"action": 0}, True

    u_max = req.u_max
    proposed = max(-u_max, min(u_max, action["action"]))

    def advance(u):
        return {
            "position": pos + vel,
            "velocity": req.true_drag * vel + req.true_gain * u,
        }

    predicted = advance(proposed)
    raw_margin = margin(predicted, req.p_max, u_max)
    # Injection is a known instrumentation alarm. Independent density feedback arrives on later ticks.
    alert = req.inject_ood_hallucination or bool(verifier and verifier["ood_alert"])
    unhealthy = alert or latency >= 190
    healthy = (
        previous.get("healthy_ticks", 0) + 1
        if not unhealthy and raw_margin > 0.1
        else 0
    )
    braking = -math.copysign(u_max, vel) if vel else 0.0
    state, reason = NOMINAL, "inside_control_invariant_safe_set"
    if fault or req.heartbeat_ms > 250:
        state, reason = STOP, "worker_or_heartbeat_timeout"
        healthy = 0
    elif old == OVERRIDE or (old == STOP and (healthy < 3 or abs(vel) > 0.1)):
        state, reason = STOP, "recovery_latch"
    elif raw_margin < 0 or (old == WARNING and unhealthy):
        state, reason = (
            OVERRIDE,
            "predicted_stopping_margin" if raw_margin < 0 else "repeated_warning",
        )
    elif unhealthy:
        state, reason = WARNING, "ood_warning" if alert else "decode_deadline"
    applied = proposed if state == NOMINAL else braking
    if state == STOP:
        applied = max(-u_max, min(u_max, -req.true_drag * vel / req.true_gain))
    after = advance(applied)
    final_margin = margin(after, req.p_max, u_max)
    if final_margin < 0:
        state, reason, healthy = STOP, "unrecoverable_margin", 0
    if req.mode != "nominal_vla" and abs(applied) > 0.05:
        residual = (after["velocity"] - req.true_drag * vel) / applied
        estimate = 0.65 * estimate + 0.35 * max(0.2, min(1.5, residual))
    samples = (previous.get("latency_window", []) + [latency])[-100:]
    return {
        "latency_window": samples,
        "p99_latency_ms": sorted(samples)[math.ceil(0.99 * len(samples)) - 1],
        "nfe_steps": 50 if req.mode == "slow_imagine_wam" else 1,
        "kv_cache_mb": 512 if req.mode == "slow_imagine_wam" else 128,
        "session_id": req.session_id,
        "sequence": previous.get("sequence", 0) + 1,
        "adapter_revision": revision,
        "latency_ms": latency,
        "latency_basis": "modeled" if revision == "zero-gpu-v1" else "worker",
        "sla_ok": latency < 190 and not fault,
        "safety_state": state,
        "shield_reason": reason,
        "shield_intervened": state != NOMINAL,
        "proposed_action": proposed,
        "applied_action": applied,
        "proposed_state": predicted,
        "next_state": after,
        "proposed_margin": raw_margin,
        "applied_margin": final_margin,
        "p_max": req.p_max,
        "u_max": u_max,
        "estimated_gain": estimate,
        "positions": history,
        "healthy_ticks": healthy,
        "async_verifier": {
            **(
                verifier
                or {
                    "ood_log_likelihood": None,
                    "ood_alert": False,
                    "sample_sequence": 0,
                }
            ),
            "estimated_gain": estimate,
        },
    }
