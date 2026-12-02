"""Synthetic probes calibrated to lab 08 and the four-axis API fixture."""

from fastapi import HTTPException

AXES = (
    "control_purity",
    "physics_conservation",
    "loop_closure_score",
    "closed_loop_utility",
)
COMMANDS = dict(zip(AXES, ("MOVE_FWD", "PUSH_3D", "TURN_YAW", "API_CALL")))
# Counts out of one hundred deterministic cases. Lab 08 supplies visual, physics and utility.
PROFILES = {
    "Renderer_2D_Glossy": (94, 41, 38, 28, 31),
    "World_On_Rails_Sim": (89, 64, 62, 50, 44),
    "Latent_JEPA_Planner": (45, 85, 81, 72, 84),
    "Hybrid_3D_WAM": (82, 90, 91, 93, 92),
}
THRESHOLD = 80


def probe(name, payload):
    profile = PROFILES[name]
    axis = payload["axis"]
    if payload["command"] != COMMANDS[axis]:
        raise ValueError("Incompatible canonical command")
    # Each case observes a displacement, mass, reprojection, or final task bit.
    defaults = {
        "control_purity": (1, -1),
        "physics_conservation": (1, 0.6),
        "loop_closure_score": (1, 6),
        "closed_loop_utility": (1, 0),
    }
    good, bad = defaults[axis]
    return {
        "visual_proxy": profile[0],
        "observations": [
            good if i < profile[1 + AXES.index(axis)] else bad for i in range(100)
        ],
    }


def bench(req, registry):
    names = req.adapters or [n for n, a in registry.items() if "probe" in a.operations]
    if len(set(names)) != len(names):
        raise HTTPException(422, "Duplicate adapter")
    results = []
    for name in names:
        from .adapters import dispatch

        row = {"adapter": name, "traces": []}
        for axis, command in COMMANDS.items():
            reply, revision = dispatch(
                registry, name, "probe", {"axis": axis, "command": command}
            )
            samples = reply["observations"]

            def passes(value):
                if axis == "loop_closure_score":
                    return 0 <= value < 2
                if axis == "physics_conservation":
                    return abs(value - 1) <= 0.02
                return value > 0

            flags = [passes(v) for v in samples]
            row[axis] = 100 * sum(flags) / len(flags)
            failing = next((i for i, ok in enumerate(flags) if not ok), 0)
            row["traces"].append(
                {
                    "axis": axis,
                    "command": command,
                    "case_index": failing,
                    "observed": samples[failing],
                    "case_passed": flags[failing],
                    "score": row[axis],
                    "threshold": THRESHOLD,
                }
            )
            row.update(visual_proxy=reply["visual_proxy"], revision=revision)
        row["certified"] = all(row[k] >= THRESHOLD for k in AXES)
        results.append(row)
    visual = max(results, key=lambda r: r["visual_proxy"])
    loss = (
        max(r["closed_loop_utility"] for r in results) - visual["closed_loop_utility"]
    )
    return {
        "results": results,
        "proxy_inversion_detected": loss > 0,
        "proxy_selection_utility_loss_pts": loss,
        "suite_id": req.suite_id,
        "evidence": "deterministic reference probes or configured adapter observations",
    }
