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
