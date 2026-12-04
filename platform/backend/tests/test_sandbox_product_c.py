import os

import pytest
from app.engines.code_sandbox import Invalid


@pytest.mark.parametrize(
    "statement",
    [
        "import math",
        "from math import pi",
        "global state",
        "del state['x']",
        "return state.__class__",
        "return getattr(state, 'name')",
        "return open('unused')",
        "return eval('1')",
        "return exec('pass')",
        "return compile('1', 'x', 'eval')",
        "return __import__('math')",
        "return (lambda: 1)()",
        "return step(state, action)",
        "while True: pass",
        "return state.items()",
    ],
)
def test_allowlist_rejects_unsupported_constructs(api, statement):
    model = {
        "name": "policy",
        "initial_state": {},
        "invariants": ["True"],
        "code": "def step(state, action):\n    " + statement,
    }
    assert api.post("sandbox/compile", json=model).status_code == 422


def test_template_contract_and_intermediate_violation(api, contracts):
    group = contracts["product_c_executable_sandbox"]
    out = api.post("sandbox/dry-run", json=group["request"]).raise_for_status().json()
    assert out["first_violation_step"] == 2 and not out["safe_to_execute"]
    assert out["violated_invariants"] == group["response"]["violated_invariants"]
    for t in api.get("sandbox/templates").json():
        result = (
            api.post("sandbox/dry-run", json={"model_id": t["name"], "plan": t["plan"]})
            .raise_for_status()
            .json()
        )
        assert not result["safe_to_execute"]
        if t["name"] == "deploy_rollback_guard":
            assert result["trace"][-1]["ok"]


def test_invariant_code_and_deadline(api):
    base = {
        "name": "test",
        "code": "def step(state, action):\n    return state",
        "initial_state": {},
    }
    assert (
        api.post(
            "sandbox/compile", json={**base, "invariants": ["state.__class__"]}
        ).status_code
        == 422
    )
    from app.engines.code_sandbox import invoke_worker
    import sys

    # A trusted sleeping worker tests the supervisor independently of AST policy.
    with pytest.raises(Invalid, match="deadline"):
        invoke_worker(
            [
                sys.executable,
                "-I",
                "-S",
                "-c",
                "import time;print('READY',flush=True);input();time.sleep(5)",
            ],
            "{}",
        )


@pytest.mark.parametrize("environment", ["staging", "production"])
def test_sandbox_execution_fails_closed_without_production_isolation(
    api, monkeypatch, environment
):
    monkeypatch.setenv("WORLDOS_ENVIRONMENT", environment)
    headers = {}
    if environment == "production":
        token = "test-api-token-that-is-long-enough-000000"
        monkeypatch.setenv("WORLDOS_API_TOKEN", token)
        headers["Authorization"] = f"Bearer {token}"

    model = api.post(
        "sandbox/compile",
        headers=headers,
        json={
            "name": "production-isolation-check",
            "code": "def step(state, action):\n    return state",
            "initial_state": {},
            "invariants": ["True"],
        },
    )
    assert model.status_code == 200, model.text

    response = api.post(
        "sandbox/dry-run",
        headers=headers,
        json={"model_id": model.json()["model_id"], "plan": [{}]},
    )
    assert response.status_code == 503
    assert "isolated runner" in response.json()["detail"]


@pytest.mark.skipif(
    not os.getenv("WORLDOS_SANDBOX_TEST_IMAGE"),
    reason="A built sandbox runner image is required for this integration test.",
)
def test_configured_docker_runner_executes_production_sandbox(monkeypatch):
    from app.engines.code_sandbox import execute

    monkeypatch.setenv("WORLDOS_ENVIRONMENT", "production")
    monkeypatch.setenv("WORLDOS_SANDBOX_RUNNER", "docker")
    monkeypatch.setenv("WORLDOS_SANDBOX_DOCKER_IMAGE", os.environ["WORLDOS_SANDBOX_TEST_IMAGE"])
    result = execute(
        {
            "code": "def step(state, action):\n    return {'count': state['count'] + action['delta']}",
            "invariants": ["state['count'] >= 0"],
        },
        [{"delta": 2}],
        {"count": 3},
    )
    assert result["safe_to_execute"] is True
    assert result["trace"][-1]["state"] == {"count": 5}


def test_counterexample_and_repair_replay(api):
    base = {
        "name": "counter",
        "initial_state": {"x": 0},
        "invariants": ["state['x'] >= 0"],
    }

    def model(expr):
        return api.post(
            "sandbox/compile",
            json={
                **base,
                "code": "def step(state, action):\n    return {'x':" + expr + "}",
            },
        ).json()["model_id"]

    old = model("0")
    run = api.post("sandbox/dry-run", json={"model_id": old, "plan": [{}]}).json()
    case = api.post(
        "sandbox/counterexample",
        json={"run_id": run["run_id"], "step": 1, "observed_state": {"x": 1}},
    ).json()
    assert case["diff"] == [
        {"path": "/x", "operation": "replace", "predicted": 0, "observed": 1}
    ]
    repaired = (
        api.post("sandbox/counterexample/" + case["case_id"] + "/repair")
        .raise_for_status()
        .json()
    )
    assert repaired["passed"] and repaired["checks"][0]["case_id"] == case["case_id"]
    path = "sandbox/counterexample/" + case["case_id"] + "/replay/"
    assert not api.post(path + old).json()["passed"]
    assert api.post(path + model("1")).json()["passed"]
