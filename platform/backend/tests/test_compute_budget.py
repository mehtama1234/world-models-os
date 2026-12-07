import pytest


METHODS = ["video_diffusion", "flow_map", "fast_wam", "latent_jepa"]


def request_body():
    return {
        "comparison_unit": "model_decision",
        "hourly_price_usd": 3,
        "utilization": 1,
        "batch_size": 2,
        "memory_bandwidth_mb_per_ms": 10,
        "queue_delay_ms": 3,
        "overhead_ms": 2,
        "gpu_memory_limit_mb": 600,
        "methods": [
            {"method": method, "evaluations": 2, "compute_ms_per_evaluation": 1,
             "memory_traffic_mb_per_evaluation": 50, "peak_memory_mb_at_batch": 500,
             "basis": "illustrative"}
            for method in METHODS
        ],
    }


def test_compute_budget_uses_input_bound_and_separates_queue_from_gpu_cost(api):
    response = api.post("economics/compare", json=request_body())
    assert response.status_code == 200, response.text
    report = response.json()
    row = report["rows"][0]
    assert report["decision"] == "SCENARIO_ONLY"
    assert report["assertions_authenticated"] is False
    assert row["compute_bound_ms"] == 1
    assert row["bandwidth_bound_ms"] == 10
    assert row["service_ms"] == 22
    assert row["modeled_response_ms"] == 25
    assert row["estimated_usd_per_1000_units"] == pytest.approx(1000 * 22 * 3 / (3_600_000 * 2))
    assert row["memory_feasible"] is True
    assert row["input_basis"] == "ILLUSTRATIVE_SCENARIO"


def test_compute_budget_reports_memory_infeasibility_and_unverified_measurements(api):
    body = request_body()
    body["gpu_memory_limit_mb"] = 400
    measured = body["methods"][1]
    measured.update({"basis": "target_measurement", "source_ref": "evidence://bench/run-1",
        "source_sha256": "a" * 64})
    report = api.post("economics/compare", json=body).raise_for_status().json()
    assert report["rows"][0]["memory_feasible"] is False
    assert report["rows"][0]["estimated_usd_per_1000_units"] is None
    assert report["rows"][1]["input_basis"] == "CALLER_SUPPLIED_UNVERIFIED"
    assert report["rows"][1]["source_ref"] == "evidence://bench/run-1"
    assert report["rows"][1]["source_sha256"] == "a" * 64
    assert report["assertions_authenticated"] is False


def test_compute_budget_keeps_memory_fit_unknown_without_peak_or_device_limit(api):
    body = request_body()
    body["gpu_memory_limit_mb"] = None
    body["methods"][0]["peak_memory_mb_at_batch"] = None
    row = api.post("economics/compare", json=body).raise_for_status().json()["rows"][0]
    assert row["memory_feasible"] is None
    assert row["estimated_usd_per_1000_units"] is not None


def test_compute_budget_rejects_duplicate_methods_and_unpinned_measurements(api):
    body = request_body()
    body["methods"][3]["method"] = body["methods"][2]["method"]
    assert api.post("economics/compare", json=body).status_code == 422

    body = request_body()
    body["methods"][0]["basis"] = "target_measurement"
    assert api.post("economics/compare", json=body).status_code == 422


def test_compute_budget_rejects_non_finite_and_invalid_numeric_inputs(api):
    body = request_body()
    body["methods"][0]["compute_ms_per_evaluation"] = float("nan")
    from app.routers.papers import ComputeBudgetInput
    with pytest.raises(ValueError):
        ComputeBudgetInput.model_validate(body)

    body = request_body()
    body["utilization"] = 0
    assert api.post("economics/compare", json=body).status_code == 422
