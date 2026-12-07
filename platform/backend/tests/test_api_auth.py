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


def test_readiness_reports_database_and_auth_without_exposing_secrets(api, monkeypatch):
    monkeypatch.setenv("WORLDOS_ENVIRONMENT", "development")
    monkeypatch.setenv("WORLDOS_REQUIRE_API_AUTH", "false")
    monkeypatch.delenv("WORLDOS_API_TOKEN", raising=False)

    response = api.get("ready")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ready",
        "checks": {
            "database": "ready",
            "production_persistence": "not_required",
            "api_write_authorization": "not_required",
            "metrics_scrape_authorization": "not_required",
        },
        "scope": "application database connectivity, production PostgreSQL persistence, API write and metrics scrape authorization only; external workers, devices, partner evidence, billing, and physical readiness are not checked",
    }


def test_readiness_openapi_documents_ready_and_not_ready_response_shapes(api):
    from app.main import app

    operation = app.openapi()["paths"]["/api/v1/ready"]["get"]

    assert operation["operationId"] == "readiness_api_v1_ready_get"
    assert operation["responses"]["200"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/ReadinessResponse"
    }
    assert operation["responses"]["503"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/ReadinessResponse"
    }


def test_readiness_fails_closed_for_production_without_write_auth(api, monkeypatch):
    monkeypatch.setenv("WORLDOS_ENVIRONMENT", "production")
    monkeypatch.setenv("WORLDOS_REQUIRE_API_AUTH", "false")
    monkeypatch.delenv("WORLDOS_API_TOKEN", raising=False)

    response = api.get("ready")

    assert response.status_code == 503
    assert response.json()["status"] == "not_ready"
    assert response.json()["checks"] == {
        "database": "ready",
        "production_persistence": "development_only",
        "api_write_authorization": "misconfigured",
        "metrics_scrape_authorization": "misconfigured",
    }
    assert "WORLDOS_API_TOKEN" not in response.text


def test_production_readiness_rejects_sqlite_even_with_write_auth(api, monkeypatch):
    monkeypatch.setenv("WORLDOS_ENVIRONMENT", "production")
    monkeypatch.setenv("WORLDOS_REQUIRE_API_AUTH", "false")
    monkeypatch.setenv("WORLDOS_API_TOKEN", TOKEN)
    monkeypatch.setenv("WORLDOS_METRICS_TOKEN", "m" * 40)

    response = api.get("ready")

    assert response.status_code == 503
    assert response.json()["checks"]["production_persistence"] == "development_only"
    assert TOKEN not in response.text


def test_readiness_passes_production_with_postgresql_and_configured_write_auth(api, monkeypatch):
    from types import SimpleNamespace
    from app import db

    sqlite_engine = db.engine
    postgres_engine = SimpleNamespace(
        dialect=SimpleNamespace(name="postgresql"),
        connect=sqlite_engine.connect,
        dispose=sqlite_engine.dispose,
    )
    monkeypatch.setattr(db, "engine", postgres_engine)
    monkeypatch.setenv("WORLDOS_ENVIRONMENT", "production")
    monkeypatch.setenv("WORLDOS_REQUIRE_API_AUTH", "false")
    monkeypatch.setenv("WORLDOS_API_TOKEN", TOKEN)
    monkeypatch.setenv("WORLDOS_METRICS_TOKEN", "m" * 40)

    response = api.get("ready")

    assert response.status_code == 200
    assert response.json()["checks"]["production_persistence"] == "ready"
    assert response.json()["checks"]["api_write_authorization"] == "configured"
    assert response.json()["checks"]["metrics_scrape_authorization"] == "configured"
    assert TOKEN not in response.text


def test_readiness_fails_when_database_is_unavailable(api, monkeypatch):
    from app import db

    class FailedConnection:
        def __enter__(self):
            raise RuntimeError("private database failure detail")

        def __exit__(self, *_args):
            return False

    class UnavailableEngine:
        def connect(self):
            return FailedConnection()

        def dispose(self):
            pass

    monkeypatch.setattr(db, "engine", UnavailableEngine())
    monkeypatch.setenv("WORLDOS_ENVIRONMENT", "production")
    monkeypatch.setenv("WORLDOS_API_TOKEN", TOKEN)
    monkeypatch.setenv("WORLDOS_METRICS_TOKEN", "m" * 40)

    response = api.get("ready")

    assert response.status_code == 503
    assert response.json()["checks"] == {
        "database": "unavailable",
        "production_persistence": "unavailable",
        "api_write_authorization": "configured",
        "metrics_scrape_authorization": "configured",
    }
    assert "private database failure detail" not in response.text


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


def test_metrics_uses_separate_production_scrape_token(api, monkeypatch):
    api_token = "a" * 40
    metrics_token = "m" * 40
    monkeypatch.setenv("WORLDOS_ENVIRONMENT", "production")
    monkeypatch.setenv("WORLDOS_REQUIRE_API_AUTH", "true")
    monkeypatch.setenv("WORLDOS_API_TOKEN", api_token)
    monkeypatch.setenv("WORLDOS_METRICS_TOKEN", metrics_token)

    assert api.get("metrics", headers={"Authorization": f"Bearer {api_token}"}).status_code == 401
    assert api.get("metrics", headers={"Authorization": f"Bearer {metrics_token}"}).status_code == 200


def test_metrics_rejects_reused_production_write_token(api, monkeypatch):
    token = "s" * 40
    monkeypatch.setenv("WORLDOS_ENVIRONMENT", "production")
    monkeypatch.setenv("WORLDOS_REQUIRE_API_AUTH", "true")
    monkeypatch.setenv("WORLDOS_API_TOKEN", token)
    monkeypatch.setenv("WORLDOS_METRICS_TOKEN", token)

    assert api.get("metrics", headers={"Authorization": f"Bearer {token}"}).status_code == 503


def test_production_requires_a_separate_metrics_token(api, monkeypatch):
    monkeypatch.setenv("WORLDOS_ENVIRONMENT", "production")
    monkeypatch.setenv("WORLDOS_REQUIRE_API_AUTH", "true")
    monkeypatch.setenv("WORLDOS_API_TOKEN", "a" * 40)
    monkeypatch.delenv("WORLDOS_METRICS_TOKEN", raising=False)

    assert api.get("metrics", headers={"Authorization": f"Bearer {'a' * 40}"}).status_code == 503
    readiness = api.get("ready")
    assert readiness.status_code == 503
    assert readiness.json()["checks"]["api_write_authorization"] == "configured"
    assert readiness.json()["checks"]["metrics_scrape_authorization"] == "misconfigured"
