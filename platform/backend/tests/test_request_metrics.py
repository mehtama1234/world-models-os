def test_metrics_scrape_uses_route_templates_and_exports_request_latency(api):
    private_identifier = "sample-run-secret-9382"
    missing_pilot = api.get(f"picking/pilots/{private_identifier}")
    health = api.get("health")

    metrics = api.get("metrics")

    assert missing_pilot.status_code == 404
    assert health.status_code == 200
    assert metrics.status_code == 200
    assert "text/plain" in metrics.headers["content-type"]
    assert 'worldos_http_requests_total{method="GET",route="/api/v1/health",status="200"}' in metrics.text
    assert 'route="/api/v1/picking/pilots/{pilot_id}",status="404"' in metrics.text
    assert "worldos_http_request_duration_seconds_bucket" in metrics.text
    assert "worldos_http_request_duration_seconds_count" in metrics.text
    assert private_identifier not in metrics.text


def test_metrics_scrape_exports_bounded_worker_route_outcomes(api):
    response = api.post("workers/route", json={
        "operation": "probe",
        "adapter": "World_On_Rails_Sim",
        "payload": {"axis": "control_purity", "command": "MOVE_FWD"},
    })
    metrics = api.get("metrics")

    assert response.status_code == 200
    assert metrics.status_code == 200
    assert "# TYPE worldos_worker_routes_total counter" in metrics.text
    assert 'worldos_worker_routes_total{outcome="success"} ' in metrics.text
    assert 'worldos_worker_route_attempts_total{result="success"} ' in metrics.text
    assert "worldos_worker_routes_total{worker_id=" not in metrics.text
    assert "worldos_worker_routes_total{route_id=" not in metrics.text
