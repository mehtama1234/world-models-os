import pytest

TOKEN = "s" * 32


@pytest.mark.parametrize(
    "required,configured,authorization,status",
    [
        ("false", None, None, 404),
        ("false", "short-token", None, 503),
        ("false", "é" * 32, None, 503),
        ("false", TOKEN, "Bearer wrong", 401),
        ("false", TOKEN, f"Bearer {TOKEN}", 404),
        ("true", None, None, 503),
        ("true", TOKEN, None, 401),
        ("true", TOKEN, f"Bearer {TOKEN}", 404),
        ("maybe", TOKEN, f"Bearer {TOKEN}", 503),
    ],
)
def test_api_write_authorization_configuration(api, monkeypatch, required, configured, authorization, status):
    monkeypatch.setenv("WORLDOS_ENVIRONMENT", "development")
    monkeypatch.setenv("WORLDOS_REQUIRE_API_AUTH", required)
    if configured is None:
        monkeypatch.delenv("WORLDOS_API_TOKEN", raising=False)
    else:
        monkeypatch.setenv("WORLDOS_API_TOKEN", configured)
    headers = {"Authorization": authorization} if authorization else {}

    response = api.post("__auth_probe", headers=headers)

    assert response.status_code == status


def test_api_reads_remain_public_when_write_auth_is_configured(api, monkeypatch):
    monkeypatch.setenv("WORLDOS_ENVIRONMENT", "development")
    monkeypatch.setenv("WORLDOS_REQUIRE_API_AUTH", "true")
    monkeypatch.setenv("WORLDOS_API_TOKEN", TOKEN)

    assert api.get("health").status_code == 200


def test_metrics_scrape_requires_configured_bearer_token(api, monkeypatch):
    monkeypatch.setenv("WORLDOS_ENVIRONMENT", "development")
    monkeypatch.setenv("WORLDOS_REQUIRE_API_AUTH", "true")
    monkeypatch.setenv("WORLDOS_API_TOKEN", TOKEN)

    assert api.get("metrics").status_code == 401
    assert api.get("metrics", headers={"Authorization": f"Bearer {TOKEN}"}).status_code == 200


def test_metrics_scrape_fails_closed_in_production_without_token(api, monkeypatch):
    monkeypatch.setenv("WORLDOS_ENVIRONMENT", "production")
    monkeypatch.setenv("WORLDOS_REQUIRE_API_AUTH", "false")
    monkeypatch.delenv("WORLDOS_API_TOKEN", raising=False)

    assert api.get("metrics").status_code == 503


def test_metrics_scrape_remains_public_in_development_without_auth(api, monkeypatch):
    monkeypatch.setenv("WORLDOS_ENVIRONMENT", "development")
    monkeypatch.setenv("WORLDOS_REQUIRE_API_AUTH", "false")
    monkeypatch.delenv("WORLDOS_API_TOKEN", raising=False)

    assert api.get("metrics").status_code == 200


def test_api_write_gate_wraps_real_mutation(api, monkeypatch):
    monkeypatch.setenv("WORLDOS_ENVIRONMENT", "development")
    monkeypatch.setenv("WORLDOS_REQUIRE_API_AUTH", "true")
    monkeypatch.setenv("WORLDOS_API_TOKEN", TOKEN)
    payload = {"suite_id": "core_4axis_v1"}

    denied = api.post("truthbench/runs", json=payload)
    accepted = api.post("truthbench/runs", json=payload, headers={"Authorization": f"Bearer {TOKEN}"})

    assert denied.status_code == 401
    assert accepted.status_code == 200


def test_production_environment_requires_valid_gateway_token(api, monkeypatch):
    monkeypatch.setenv("WORLDOS_ENVIRONMENT", "production")
    monkeypatch.setenv("WORLDOS_REQUIRE_API_AUTH", "false")
    monkeypatch.delenv("WORLDOS_API_TOKEN", raising=False)

    assert api.post("__auth_probe").status_code == 503

    monkeypatch.setenv("WORLDOS_API_TOKEN", TOKEN)
    assert api.post("__auth_probe").status_code == 401
    assert api.post("__auth_probe", headers={"Authorization": f"Bearer {TOKEN}"}).status_code == 404

    monkeypatch.setenv("WORLDOS_ENVIRONMENT", "prodution")
    assert api.post("__auth_probe", headers={"Authorization": f"Bearer {TOKEN}"}).status_code == 503


def test_cors_allows_gateway_bearer_header(api):
    response = api.options(
        "papers",
        headers={
            "Origin": "http://localhost:3000",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "authorization,content-type",
        },
    )

    assert response.status_code == 200
    assert "authorization" in response.headers["access-control-allow-headers"].lower()
