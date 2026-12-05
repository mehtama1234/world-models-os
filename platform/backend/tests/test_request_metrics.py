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


def test_worker_route_counters_survive_metrics_registry_restart(api):
    from app import db
    from app.worker_route_metrics import WorkerRouteMetrics

    first_process = WorkerRouteMetrics()
    first_process.observe_route("fallback", ["error", "success"])
    restarted_process = WorkerRouteMetrics()
    metrics = restarted_process.render(db.engine)

    assert 'worldos_worker_routes_total{outcome="fallback"} 1' in metrics
    assert 'worldos_worker_route_attempts_total{result="error"} 1' in metrics
    assert 'worldos_worker_route_attempts_total{result="success"} 1' in metrics
    assert "worldos_worker_route_metrics_storage_available 1" in metrics


def test_worker_route_counter_write_failures_are_visible_and_scrape_flushes_pending(api, monkeypatch):
    from app import db
    from app.worker_route_metrics import WorkerRouteMetrics

    metrics = WorkerRouteMetrics()
    increment = db.increment_worker_route_counters

    def fail_write(conn, increments):
        raise RuntimeError("database write unavailable")

    monkeypatch.setattr(db, "increment_worker_route_counters", fail_write)
    metrics.observe_route("fallback", ["error", "success"])
    unavailable = metrics.render(db.engine)

    assert 'worldos_worker_routes_total{outcome="fallback"} 1' in unavailable
    assert 'worldos_worker_route_attempts_total{result="error"} 1' in unavailable
    assert "worldos_worker_route_metrics_storage_available 0" in unavailable

    monkeypatch.setattr(db, "increment_worker_route_counters", increment)
    recovered = metrics.render(db.engine)
    repeated = metrics.render(db.engine)

    assert 'worldos_worker_routes_total{outcome="fallback"} 1' in recovered
    assert 'worldos_worker_route_attempts_total{result="error"} 1' in recovered
    assert "worldos_worker_route_metrics_storage_available 1" in recovered
    assert 'worldos_worker_routes_total{outcome="fallback"} 1' in repeated
    assert 'worldos_worker_route_attempts_total{result="error"} 1' in repeated
