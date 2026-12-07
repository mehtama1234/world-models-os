"""End-to-end tests for Multi-Site Progressive Fleet Rollout & Auto-Rollback Control Plane."""

import hashlib
import os
from datetime import datetime, timezone
from uuid import uuid4

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, delete, func, select, update
from sqlalchemy import inspect

from app import db
from app.engines import fleet as fleet_engine
from app.engines.fleet import fleet_event_index, fleet_states
from app.routers import fleet as fleet_router
from app.routers import episodes as episodes_router
from app.routers import kernel as kernel_router
from app.routers import picking as picking_router


@pytest.fixture
def fleet_api(tmp_path, monkeypatch):
    engine = create_engine("sqlite:///" + str(tmp_path / "fleet_test.db"))
    db.meta.create_all(engine)
    monkeypatch.setattr(db, "engine", engine)

    test_app = FastAPI()
    test_app.include_router(kernel_router.router, prefix="/api/v1")
    test_app.include_router(episodes_router.router, prefix="/api/v1")
    test_app.include_router(picking_router.router, prefix="/api/v1")
    test_app.include_router(fleet_router.router, prefix="/api/v1")
    with TestClient(test_app, base_url="http://testserver/api/v1/") as client:
        yield client, engine
    engine.dispose()


CLEAN_TRAIN = [
    {"episode_id": "tr_1", "source_episode_hash": "src_a"},
    {"episode_id": "tr_2", "source_episode_hash": "src_b"},
]
CLEAN_VAL = [
    {"episode_id": "va_1", "source_episode_hash": "src_c"},
]
LEAKED_VAL = [
    {"episode_id": "va_leak", "source_episode_hash": "src_a"},
]
STRATA = [
    {
        "site": "hq_cell_a",
        "task_family": "bin_picking",
        "observed_pairs": 12,
        "failures": 1,
    },
    {
        "site": "external_warehouse_b",
        "task_family": "bin_picking",
        "observed_pairs": 10,
        "failures": 2,
    },
]
SITES = ["hq_cell_a", "external_warehouse_b", "partner_dock_c"]


def _run_cycle(client, **overrides):
    payload = {
        "scenario": "hybrid_certified_fleet_release",
        "adapter": "Hybrid_3D_WAM",
        "horizon_steps": 20,
        "use_dino": True,
        "setup_shift": 0.0,
        "dynamics_shift": 0.0,
        "replan_stride": 4,
        "train_episodes": CLEAN_TRAIN,
        "val_episodes": CLEAN_VAL,
        "planned_steps": 4800,
        "strata": STRATA,
        "budget_pairs": 24,
        "physical_certificate_state": "RELEASE",
        "field_frame_registered": True,
    }
    payload.update(overrides)
    resp = client.post("kernel/cycle", json=payload)
    assert resp.status_code == 200
    return resp.json()


def _create_recovery_study(client, study_key, physical_refs):
    study = client.post("picking/studies", json={
        "study_key": study_key, "cell": "hq_cell_a", "site": "hq_cell_a",
        "task_family": "bin_picking", "gripper": "g1",
        "incumbent": "incumbent-v4", "candidate": "candidate-v5",
        "forecast_source": "recovery-test", "metric": "pick_success",
        "release_rule": {"allowed_failed_pairs": 0},
        "conditions": [
            {"setup": "bin_picking_pair_1", "incumbent_probability": 0.7,
             "candidate_probability": 0.7, "minutes_per_trial": 1},
            {"setup": "bin_picking_pair_2", "incumbent_probability": 0.7,
             "candidate_probability": 0.7, "minutes_per_trial": 1},
            {"setup": "bin_picking_pair_3", "incumbent_probability": 0.7,
             "candidate_probability": 0.7, "minutes_per_trial": 1},
        ],
    })
    assert study.status_code == 200, study.text
    manifests = {}
    for trial, run_ref in zip(study.json()["trials"], physical_refs):
        episode_id = f"{study_key}-{trial['trial_id'][:10]}"
        source_sha = hashlib.sha256(f"{study_key}:{run_ref}".encode()).hexdigest()
        manifest = client.post("episodes", json={
            "site": "hq_cell_a", "task_family": "bin_picking",
            "episode_id": episode_id, "source_episode_sha256": source_sha,
            "physical_run_ref": run_ref, "policy_revision": trial["revision"],
            "study_ref": study.json()["study"]["study_id"], "trial_ref": trial["trial_id"],
            "setup_id": trial["setup"], "sampling_frame_ref": "fixture-frame-hq",
            "recorded_at": datetime.now(timezone.utc).isoformat(),
            "consent_record_ref": "fixture-consent-record",
            "privacy_review_ref": "fixture-privacy-review",
            "retention_policy_ref": "fixture-retention-policy",
        })
        assert manifest.status_code == 200, manifest.text
        manifests[run_ref] = {
            "episode_id": episode_id,
            "source_episode_sha256": source_sha,
            "physical_run_ref": run_ref,
            "episode_manifest_id": manifest.json()["episode_manifest_id"],
        }
        measured = client.post(
            f"picking/studies/{study.json()['study']['study_id']}/trials/{trial['trial_id']}/observation",
            json={"physical_run_ref": run_ref, "operator": "test-operator",
                  "measured_at": datetime.now(timezone.utc).isoformat(),
                  "items_lifted": 1, "pick_succeeded": True,
                  "cycle_seconds": 1, "intervened": False,
                  "episode_manifest_id": manifests[run_ref]["episode_manifest_id"]},
        )
        assert measured.status_code == 200, measured.text
    return study.json()["study"]["study_id"], manifests


def _seal_recovery_certificate(client, study_id):
    certificate = client.post(f"picking/studies/{study_id}/decision")
    assert certificate.status_code == 200, certificate.text
    assert certificate.json()["decision"]["state"] == "RELEASE"
    return certificate.json()["decision_id"]


def _create_recovery_certificate(client, study_key, physical_refs):
    study_id, manifests = _create_recovery_study(client, study_key, physical_refs)
    return _seal_recovery_certificate(client, study_id), manifests


def _recovery_episode(manifest):
    return {
        "episode_id": manifest["episode_id"],
        "source_episode_hash": manifest["source_episode_sha256"],
        "physical_run_ref": manifest["physical_run_ref"],
        "episode_manifest_id": manifest["episode_manifest_id"],
    }


def test_1_zero_trust_rejects_blocked_and_insufficient_field_support(fleet_api):
    client, engine = fleet_api

    # 1a. BLOCKED cycle (un-certified adapter + leaked validation split)
    blocked = _run_cycle(
        client,
        scenario="blocked_rollout_check",
        adapter="Cosmo_Small_WAM_NoDINO",
        use_dino=False,
        val_episodes=LEAKED_VAL,
    )
    assert blocked["passport"]["status"] == "BLOCKED"

    resp_blocked = client.post(
        "fleet/deployments",
        json={
            "cycle_id": blocked["cycle_id"],
            "candidate_revision": "rev_cand_v2",
            "incumbent_revision": "rev_stable_v1",
            "sites": SITES,
        },
    )
    assert resp_blocked.status_code == 409
    assert "BLOCKED" in resp_blocked.json()["detail"]

    # 1b. INSUFFICIENT_FIELD_SUPPORT cycle (missing registered field frame)
    insufficient = _run_cycle(
        client,
        scenario="insufficient_field_support_check",
        field_frame_registered=False,
    )
    assert insufficient["passport"]["status"] == "INSUFFICIENT_FIELD_SUPPORT"

    resp_insuff = client.post(
        "fleet/deployments",
        json={
            "cycle_id": insufficient["cycle_id"],
            "candidate_revision": "rev_cand_v2",
            "incumbent_revision": "rev_stable_v1",
            "sites": SITES,
        },
    )
    assert resp_insuff.status_code == 409
    assert "INSUFFICIENT_FIELD_SUPPORT" in resp_insuff.json()["detail"]

    # 1c. allow_shadow_if_unissued=True creates SHADOW_LOCKED deployment that cannot promote
    shadow_resp = client.post(
        "fleet/deployments",
        json={
            "cycle_id": insufficient["cycle_id"],
            "candidate_revision": "rev_cand_v2",
            "incumbent_revision": "rev_stable_v1",
            "sites": SITES,
            "allow_shadow_if_unissued": True,
        },
    )
    assert shadow_resp.status_code == 200
    shadow_dep = shadow_resp.json()
    assert shadow_dep["fleet_status"] == "SHADOW_LOCKED"
    assert shadow_dep["actuators_locked"] is True

    assert shadow_dep["current_stage"] == "SHADOW"

    promote_locked = client.post(f"fleet/deployments/{shadow_dep['deployment_id']}/promote")
    assert promote_locked.status_code == 409

    # 1d. Tampered kernel chain is rejected with HTTP 409 even for ISSUED passport
    issued = _run_cycle(client, scenario="tampered_chain_check")
    assert issued["passport"]["status"] == "ISSUED"
    with engine.begin() as conn:
        conn.execute(
            delete(db.records).where(
                db.records.c.id == issued["passport"]["passport_id"]
            )
        )
    resp_tampered = client.post(
        "fleet/deployments",
        json={
            "cycle_id": issued["cycle_id"],
            "candidate_revision": "rev_cand_v2",
            "incumbent_revision": "rev_stable_v1",
            "sites": SITES,
        },
    )
    assert resp_tampered.status_code == 409
    assert "chain invalid" in resp_tampered.json()["detail"].lower()


def test_staging_physical_assertions_cannot_start_active_fleet(fleet_api, monkeypatch):
    client, _ = fleet_api
    monkeypatch.setenv("WORLDOS_ENVIRONMENT", "staging")
    cycle = _run_cycle(
        client,
        scenario="staging_unverified_physical_evidence",
        physical_certificate_state="RELEASE",
        field_frame_registered=True,
    )
    assert cycle["passport"]["status"] == "INSUFFICIENT_FIELD_SUPPORT"
    assert cycle["passport"]["deployment_generalization"] == "UNKNOWN"

    payload = {
        "cycle_id": cycle["cycle_id"],
        "candidate_revision": "candidate-unverified-physical",
        "incumbent_revision": "incumbent-stable",
        "sites": SITES,
    }
    rejected = client.post("fleet/deployments", json=payload)
    assert rejected.status_code == 409
    assert "INSUFFICIENT_FIELD_SUPPORT" in rejected.json()["detail"]

    shadow = client.post(
        "fleet/deployments",
        json={**payload, "allow_shadow_if_unissued": True},
    )
    assert shadow.status_code == 200
    assert shadow.json()["fleet_status"] == "SHADOW_LOCKED"
    assert shadow.json()["actuators_locked"] is True


def test_fresh_physical_pairs_recertify_and_resume_rolled_back_stratum(fleet_api, monkeypatch):
    client, engine = fleet_api
    cycle = _run_cycle(client, scenario="recovery_seed")
    created = client.post("fleet/deployments", json={
        "cycle_id": cycle["cycle_id"], "candidate_revision": "candidate-v5",
        "incumbent_revision": "incumbent-v4", "sites": ["hq_cell_a"],
    })
    assert created.status_code == 200, created.text
    deployment_id = created.json()["deployment_id"]
    stale_refs = [f"stale-recovery-run-{i}" for i in range(6)]
    stale_study_id, stale_manifests = _create_recovery_study(
        client, "stale-recovery-certificate", stale_refs
    )
    rolled_back = client.post(f"fleet/deployments/{deployment_id}/telemetry", json={
        "site": "hq_cell_a", "latency_ms": 300, "observed_pairs": 2,
        "failures": 0, "task_family": "bin_picking",
    })
    assert rolled_back.status_code == 200
    assert rolled_back.json()["fleet_status"] == "HALTED_ROLLBACK"

    stale_certificate_id = _seal_recovery_certificate(client, stale_study_id)
    stale_recovery = client.post(f"fleet/deployments/{deployment_id}/resume", json={
        "site": "hq_cell_a", "task_family": "bin_picking",
        "train_episodes": [
            _recovery_episode(stale_manifests[stale_refs[1]]),
            _recovery_episode(stale_manifests[stale_refs[3]]),
        ],
        "val_episodes": [_recovery_episode(stale_manifests[stale_refs[5]])],
        "planned_steps": 4800, "physical_certificate_id": stale_certificate_id,
    })
    assert stale_recovery.status_code == 409
    assert "observation must be recorded after the rollback" in stale_recovery.json()["detail"]

    physical_refs = [f"recovery-run-{i}" for i in range(6)]
    certificate_id, fresh_manifests = _create_recovery_certificate(
        client, "fresh-recovery-certificate", physical_refs
    )

    # A previously valid certificate must stop being usable if its persisted
    # payload changes after sealing. Recovery must fail closed and preserve the
    # halted deployment state.
    tampered_refs = [f"tampered-recovery-run-{i}" for i in range(6)]
    tampered_certificate_id, tampered_manifests = _create_recovery_certificate(
        client, "tampered-recovery-certificate", tampered_refs
    )
    with engine.begin() as conn:
        certificate = conn.execute(
            select(db.records.c.result).where(db.records.c.id == tampered_certificate_id)
        ).scalar_one()
        conn.execute(
            update(db.records)
            .where(db.records.c.id == tampered_certificate_id)
            .values(result={**certificate, "review_note": "modified after sealing"})
        )
    tampered_recovery = client.post(f"fleet/deployments/{deployment_id}/resume", json={
        "site": "hq_cell_a", "task_family": "bin_picking",
        "train_episodes": [
            _recovery_episode(tampered_manifests[tampered_refs[1]]),
            _recovery_episode(tampered_manifests[tampered_refs[3]]),
        ],
        "val_episodes": [_recovery_episode(tampered_manifests[tampered_refs[5]])],
        "planned_steps": 4800, "physical_certificate_id": tampered_certificate_id,
    })
    assert tampered_recovery.status_code == 409
    assert "certificate integrity verification failed" in tampered_recovery.json()["detail"]
    still_halted = client.get(f"fleet/deployments/{deployment_id}").json()
    assert still_halted["fleet_status"] == "HALTED_ROLLBACK"
    assert still_halted["sites"]["hq_cell_a"]["status"] == "ROLLED_BACK"

    leaked = client.post(f"fleet/deployments/{deployment_id}/resume", json={
        "site": "hq_cell_a", "task_family": "bin_picking",
        "train_episodes": [
            {"episode_id": "fresh-tr-1", "source_episode_hash": "same-source", "physical_run_ref": "run-1"},
            {"episode_id": "fresh-tr-2", "source_episode_hash": "tr-source-2", "physical_run_ref": "run-2"},
        ],
        "val_episodes": [{"episode_id": "fresh-va-1", "source_episode_hash": "same-source", "physical_run_ref": "run-3"}],
        "planned_steps": 4800, "physical_certificate_id": certificate_id,
    })
    assert leaked.status_code == 409

    fresh_episodes = {
        "train_episodes": [
            _recovery_episode(fresh_manifests[physical_refs[1]]),
            _recovery_episode(fresh_manifests[physical_refs[3]]),
        ],
        "val_episodes": [_recovery_episode(fresh_manifests[physical_refs[5]])],
    }
    incumbent_episodes = {
        "train_episodes": [
            _recovery_episode(fresh_manifests[physical_refs[0]]),
            _recovery_episode(fresh_manifests[physical_refs[2]]),
        ],
        "val_episodes": [_recovery_episode(fresh_manifests[physical_refs[4]])],
        "site": "hq_cell_a", "task_family": "bin_picking", "planned_steps": 4800,
        "physical_certificate_id": certificate_id,
    }
    incumbent_recovery = client.post(
        f"fleet/deployments/{deployment_id}/resume", json=incumbent_episodes
    )
    assert incumbent_recovery.status_code == 409
    assert "candidate revision" in incumbent_recovery.json()["detail"]

    production_without_manifest = {
        **fresh_episodes,
        "train_episodes": [
            {key: value for key, value in fresh_episodes["train_episodes"][0].items()
             if key != "episode_manifest_id"},
            fresh_episodes["train_episodes"][1],
        ],
        "site": "hq_cell_a", "task_family": "bin_picking", "planned_steps": 4800,
        "physical_certificate_id": certificate_id,
    }
    monkeypatch.setenv("WORLDOS_ENVIRONMENT", "production")
    missing_manifest = client.post(
        f"fleet/deployments/{deployment_id}/resume", json=production_without_manifest
    )
    assert missing_manifest.status_code == 422
    assert "require a linked episode manifest" in missing_manifest.json()["detail"]
    monkeypatch.setenv("WORLDOS_ENVIRONMENT", "test")

    relabeled_episodes = {
        **fresh_episodes,
        "train_episodes": [
            {**fresh_episodes["train_episodes"][0], "source_episode_hash": "caller-invented-hash"},
            fresh_episodes["train_episodes"][1],
        ],
        "site": "hq_cell_a", "task_family": "bin_picking", "planned_steps": 4800,
        "physical_certificate_id": certificate_id,
    }
    relabeled = client.post(
        f"fleet/deployments/{deployment_id}/resume", json=relabeled_episodes
    )
    assert relabeled.status_code == 409
    assert "lineage does not match" in relabeled.json()["detail"]

    # A failure while persisting the final fleet recovery projection must roll
    # back the newly issued kernel cycle and its complete artifact chain too.
    with engine.connect() as conn:
        records_before_failed_resume = conn.execute(
            select(func.count()).select_from(db.records)
        ).scalar_one()

    def fail_final_resume(*args, **kwargs):
        raise HTTPException(409, "simulated recovery projection write failure")

    with monkeypatch.context() as patch:
        patch.setattr(fleet_engine, "resume_after_recertification", fail_final_resume)
        failed_projection = client.post(f"fleet/deployments/{deployment_id}/resume", json={
            **fresh_episodes,
            "site": "hq_cell_a", "task_family": "bin_picking",
            "planned_steps": 4800, "physical_certificate_id": certificate_id,
        })
    assert failed_projection.status_code == 409
    assert "simulated recovery projection write failure" in failed_projection.json()["detail"]
    with engine.connect() as conn:
        records_after_failed_resume = conn.execute(
            select(func.count()).select_from(db.records)
        ).scalar_one()
    assert records_after_failed_resume == records_before_failed_resume
    still_halted = client.get(f"fleet/deployments/{deployment_id}").json()
    assert still_halted["fleet_status"] == "HALTED_ROLLBACK"
    assert still_halted["sites"]["hq_cell_a"]["status"] == "ROLLED_BACK"

    resumed = client.post(f"fleet/deployments/{deployment_id}/resume", json={
        **fresh_episodes,
        "site": "hq_cell_a", "task_family": "bin_picking",
        "planned_steps": 4800, "physical_certificate_id": certificate_id,
    })
    assert resumed.status_code == 200, resumed.text
    result = resumed.json()
    assert result["fleet_status"] == "ACTIVE"
    assert result["sites"]["hq_cell_a"]["stage"] == "SHADOW"
    assert result["sites"]["hq_cell_a"]["active_revision"] == "candidate-v5"
    assert result["events"][-1]["type"] == "RECOVERY_RESUME"

def test_postgresql_recovery_rollback_is_atomic(monkeypatch):
    url = os.getenv("WORLDOS_POSTGRES_TEST_URL")
    if not url:
        pytest.skip("WORLDOS_POSTGRES_TEST_URL is not configured")
    monkeypatch.setenv("WORLDOS_ENVIRONMENT", "test")
    engine = create_engine(url)
    db.meta.create_all(engine)
    with engine.begin() as conn:
        # Simulate the prior release's narrower PostgreSQL schema and exercise
        # the same startup migration before this release accepts traffic.
        conn.exec_driver_sql('ALTER TABLE "artifacts" ALTER COLUMN "id" TYPE VARCHAR(80)')
        conn.exec_driver_sql('ALTER TABLE "fleet_states" ALTER COLUMN "deployment_id" TYPE VARCHAR(80)')
        conn.exec_driver_sql('ALTER TABLE "fleet_event_index" ALTER COLUMN "deployment_id" TYPE VARCHAR(80)')
    db.migrate_identifier_columns(engine)
    inspector = inspect(engine)
    assert inspector.get_columns("artifacts")[0]["type"].length == db.ARTIFACT_ID_CAPACITY
    for table in ("fleet_states", "fleet_event_index"):
        column = next(item for item in inspector.get_columns(table)
                      if item["name"] == "deployment_id")
        assert column["type"].length == db.ARTIFACT_ID_CAPACITY
    monkeypatch.setattr(db, "engine", engine)
    test_app = FastAPI()
    test_app.include_router(kernel_router.router, prefix="/api/v1")
    test_app.include_router(episodes_router.router, prefix="/api/v1")
    test_app.include_router(picking_router.router, prefix="/api/v1")
    test_app.include_router(fleet_router.router, prefix="/api/v1")

    try:
        with TestClient(test_app, base_url="http://testserver/api/v1/") as client:
            suffix = uuid4().hex
            cycle = _run_cycle(client, scenario=f"postgres-atomic-recovery-{suffix}")
            deployment = client.post("fleet/deployments", json={
                "cycle_id": cycle["cycle_id"],
                "candidate_revision": "candidate-v5",
                "incumbent_revision": "incumbent-v4",
                "sites": ["hq_cell_a"],
            })
            assert deployment.status_code == 200, deployment.text
            deployment_id = deployment.json()["deployment_id"]
            rollback = client.post(f"fleet/deployments/{deployment_id}/telemetry", json={
                "site": "hq_cell_a", "latency_ms": 300,
                "observed_pairs": 2, "failures": 0,
                "task_family": "bin_picking",
            })
            assert rollback.status_code == 200, rollback.text
            assert rollback.json()["fleet_status"] == "HALTED_ROLLBACK"

            physical_refs = [f"postgres-recovery-{suffix}-{index}" for index in range(6)]
            certificate_id, manifests = _create_recovery_certificate(
                client, f"postgres-atomic-{suffix}", physical_refs
            )
            recovery = {
                "site": "hq_cell_a",
                "task_family": "bin_picking",
                "train_episodes": [
                    _recovery_episode(manifests[physical_refs[1]]),
                    _recovery_episode(manifests[physical_refs[3]]),
                ],
                "val_episodes": [_recovery_episode(manifests[physical_refs[5]])],
                "planned_steps": 4800,
                "physical_certificate_id": certificate_id,
            }
            with engine.connect() as conn:
                before = conn.execute(select(func.count()).select_from(db.records)).scalar_one()

            def fail_final_resume(*args, **kwargs):
                raise HTTPException(409, "simulated recovery projection write failure")

            with monkeypatch.context() as patch:
                patch.setattr(fleet_engine, "resume_after_recertification", fail_final_resume)
                failed = client.post(f"fleet/deployments/{deployment_id}/resume", json=recovery)

            assert failed.status_code == 409
            assert "simulated recovery projection write failure" in failed.json()["detail"]
            with engine.connect() as conn:
                after = conn.execute(select(func.count()).select_from(db.records)).scalar_one()
            assert after == before
            halted = client.get(f"fleet/deployments/{deployment_id}").json()
            assert halted["fleet_status"] == "HALTED_ROLLBACK"
            assert halted["sites"]["hq_cell_a"]["status"] == "ROLLED_BACK"
    finally:
        engine.dispose()


def test_2_certified_issued_cycle_promotes_cleanly_through_all_stages(fleet_api):
    client, _ = fleet_api
    issued = _run_cycle(client, scenario="clean_progressive_rollout")
    assert issued["passport"]["status"] == "ISSUED"

    create_resp = client.post(
        "fleet/deployments",
        json={
            "cycle_id": issued["cycle_id"],
            "candidate_revision": "hybrid_3d_wam_v4.2",
            "incumbent_revision": "hybrid_3d_wam_v4.1",
            "sites": SITES,
        },
    )
    assert create_resp.status_code == 200
    dep = create_resp.json()
    dep_id = dep["deployment_id"]
    assert dep_id.startswith("fleet_deployment_")
    assert dep["current_stage"] == "SHADOW"
    assert dep["fleet_status"] == "ACTIVE"
    assert dep["actuators_locked"] is False
    assert dep["auto_acquisition_plan"] is None
    assert dep["events"][0]["type"] == "CREATE"
    assert dep["events"][0]["sequence"] == 1
    assert dep["events"][0]["previous_event_id"] is None
    for site in SITES:
        assert dep["sites"][site]["stage"] == "SHADOW"
        assert dep["sites"][site]["active_revision"] == "hybrid_3d_wam_v4.2"
        assert dep["sites"][site]["status"] == "HEALTHY"

    # Promote SHADOW -> CANARY_10 -> CANARY_50 -> FLEET_100
    for expected_stage in ("CANARY_10", "CANARY_50", "FLEET_100"):
        p_resp = client.post(f"fleet/deployments/{dep_id}/promote")
        assert p_resp.status_code == 200
        promoted = p_resp.json()
        assert promoted["current_stage"] == expected_stage
        assert promoted["fleet_status"] == "ACTIVE"
        for site in SITES:
            assert promoted["sites"][site]["stage"] == expected_stage

    # Final promote at FLEET_100 marks deployment COMPLETED
    done_resp = client.post(f"fleet/deployments/{dep_id}/promote")
    assert done_resp.status_code == 200
    done = done_resp.json()
    assert done["current_stage"] == "FLEET_100"
    assert done["fleet_status"] == "COMPLETED"
    assert len(done["events"]) == 5
    verification = client.get(f"fleet/deployments/{dep_id}/verify-events")
    assert verification.status_code == 200
    assert verification.json()["chain_valid"] is True
    assert verification.json()["verified_events"] == 5

    # GET single and GET list reflect latest persisted state
    fetched = client.get(f"fleet/deployments/{dep_id}")
    assert fetched.status_code == 200
    assert fetched.json()["fleet_status"] == "COMPLETED"
    assert fetched.json()["current_stage"] == "FLEET_100"

    listed = client.get("fleet/deployments")
    assert listed.status_code == 200
    assert any(item["deployment_id"] == dep_id for item in listed.json())


def test_fleet_event_verification_detects_mutated_projection(fleet_api):
    client, engine = fleet_api
    issued = _run_cycle(client, scenario="fleet_event_tamper")
    created = client.post("fleet/deployments", json={
        "cycle_id": issued["cycle_id"],
        "candidate_revision": "candidate-event-test",
        "incumbent_revision": "incumbent-event-test",
        "sites": SITES,
    })
    assert created.status_code == 200, created.text
    deployment = created.json()
    verification_path = f"fleet/deployments/{deployment['deployment_id']}/verify-events"
    assert client.get(verification_path).json()["chain_valid"] is True

    tampered = client.get(f"fleet/deployments/{deployment['deployment_id']}").json()
    tampered["events"][0]["type"] = "PROMOTE"
    with engine.begin() as conn:
        conn.execute(
            update(fleet_states)
            .where(fleet_states.c.deployment_id == deployment["deployment_id"])
            .values(state_json=tampered)
        )

    verification = client.get(verification_path)
    assert verification.status_code == 200
    assert verification.json()["chain_valid"] is False
    assert verification.json()["status"] == "INVALID"


def test_fleet_event_verification_detects_mutated_artifact(fleet_api):
    client, engine = fleet_api
    issued = _run_cycle(client, scenario="fleet_event_artifact_tamper")
    created = client.post("fleet/deployments", json={
        "cycle_id": issued["cycle_id"],
        "candidate_revision": "candidate-artifact-test",
        "incumbent_revision": "incumbent-artifact-test",
        "sites": SITES,
    })
    assert created.status_code == 200, created.text
    deployment = created.json()
    event_id = deployment["events"][0]["event_id"]
    verification_path = f"fleet/deployments/{deployment['deployment_id']}/verify-events"
    assert client.get(verification_path).json()["chain_valid"] is True

    with engine.begin() as conn:
        artifact = conn.execute(
            select(db.records.c.result).where(db.records.c.id == event_id)
        ).scalar_one()
        artifact["type"] = "PROMOTE"
        conn.execute(
            update(db.records).where(db.records.c.id == event_id).values(result=artifact)
        )

    verification = client.get(verification_path)
    assert verification.status_code == 200
    assert verification.json()["chain_valid"] is False
    assert verification.json()["status"] == "INVALID"


def test_fleet_event_migration_preserves_legacy_history_as_unverified(fleet_api):
    client, engine = fleet_api
    issued = _run_cycle(client, scenario="fleet_event_legacy_migration")
    created = client.post("fleet/deployments", json={
        "cycle_id": issued["cycle_id"],
        "candidate_revision": "candidate-legacy-test",
        "incumbent_revision": "incumbent-legacy-test",
        "sites": SITES,
    })
    assert created.status_code == 200, created.text
    deployment = created.json()
    deployment_id = deployment["deployment_id"]
    verification_path = f"fleet/deployments/{deployment_id}/verify-events"
    legacy_state = client.get(f"fleet/deployments/{deployment_id}").json()
    legacy_state.pop("event_chain_version")
    legacy_state.pop("latest_event_id")
    legacy_state["events"] = [{"seq": 1, "type": "LEGACY_PROMOTE"}]
    with engine.begin() as conn:
        conn.execute(delete(fleet_event_index).where(
            fleet_event_index.c.deployment_id == deployment_id
        ))
        conn.execute(update(fleet_states).where(
            fleet_states.c.deployment_id == deployment_id
        ).values(state_json=legacy_state))

    legacy_verification = client.get(verification_path).json()
    assert legacy_verification["chain_valid"] is False
    assert legacy_verification["status"] == "LEGACY_UNVERIFIED"

    promoted = client.post(f"fleet/deployments/{deployment_id}/promote")
    assert promoted.status_code == 200, promoted.text
    assert promoted.json()["legacy_events_unverified"] == legacy_state["events"]
    verification = client.get(verification_path).json()
    assert verification["chain_valid"] is True
    assert verification["status"] == "VERIFIED_WITH_LEGACY_HISTORY"
    assert verification["verified_events"] == 1
    assert verification["legacy_events_unverified"] == 1


def test_3_live_telemetry_breach_rolls_back_site_halts_fleet_and_plans_acquisition(fleet_api):
    client, engine = fleet_api
    issued = _run_cycle(client, scenario="canary_rollback_stress")
    assert issued["passport"]["status"] == "ISSUED"

    create_resp = client.post(
        "fleet/deployments",
        json={
            "cycle_id": issued["cycle_id"],
            "candidate_revision": "hybrid_3d_wam_v4.3",
            "incumbent_revision": "hybrid_3d_wam_v4.1",
            "sites": SITES,
        },
    )
    assert create_resp.status_code == 200
    dep_id = create_resp.json()["deployment_id"]

    # Advance to CANARY_10
    prom = client.post(f"fleet/deployments/{dep_id}/promote")
    assert prom.status_code == 200
    assert prom.json()["current_stage"] == "CANARY_10"

    # Nominal telemetry on hq_cell_a keeps fleet ACTIVE
    ok_tel = client.post(
        f"fleet/deployments/{dep_id}/telemetry",
        json={
            "site": "hq_cell_a",
            "latency_ms": 118.5,
            "shield_intervened_count": 2,
            "total_ticks": 100,
            "setup_shift": 0.05,
            "dynamics_shift": 0.05,
            "horizon_steps": 20,
            "observed_pairs": 20,
            "failures": 1,
            "task_family": "bin_picking",
        },
    )
    assert ok_tel.status_code == 200
    ok_state = ok_tel.json()
    assert ok_state["fleet_status"] == "ACTIVE"
    assert ok_state["sites"]["hq_cell_a"]["status"] == "HEALTHY"
    assert ok_state["auto_acquisition_plan"] is None

    # Inject dynamics_shift=0.7 and latency_ms=235.0 on external_warehouse_b
    bad_tel = client.post(
        f"fleet/deployments/{dep_id}/telemetry",
        json={
            "site": "external_warehouse_b",
            "latency_ms": 235.0,
            "shield_intervened_count": 22,
            "total_ticks": 100,
            "setup_shift": 0.05,
            "dynamics_shift": 0.7,
            "horizon_steps": 30,
            "observed_pairs": 20,
            "failures": 6,
            "task_family": "bin_picking",
        },
    )
    assert bad_tel.status_code == 200
    halted = bad_tel.json()

    # Site flipped to ROLLED_BACK and restored to incumbent_revision
    wh_b = halted["sites"]["external_warehouse_b"]
    assert wh_b["stage"] == "ROLLED_BACK"
    assert wh_b["status"] == "ROLLED_BACK"
    assert wh_b["active_revision"] == "hybrid_3d_wam_v4.1"
    assert wh_b["primary_fault"] == "dynamics_shift"

    # Fleet halted
    assert halted["fleet_status"] == "HALTED_ROLLBACK"

    # Subsequent promote blocked with HTTP 409
    blocked_promote = client.post(f"fleet/deployments/{dep_id}/promote")
    assert blocked_promote.status_code == 409

    # Auto-acquisition plan generated, persisted, and prioritizes external_warehouse_b
    plan = halted["auto_acquisition_plan"]
    assert plan is not None
    assert plan["plan_id"].startswith("acquisition_")
    assert plan["recipes"][0]["rank"] == 1
    assert plan["recipes"][0]["site"] == "external_warehouse_b"
    assert plan["recipes"][0]["residual_fault"] == "dynamics_shift"
    assert plan["recipes"][0]["allocated_pairs"] > 0

    with engine.connect() as conn:
        stored_plan = db.get(conn, plan["plan_id"], "acquisition")
        assert stored_plan["plan_id"] == plan["plan_id"]

    # Unknown site returns 422; unknown deployment returns 404
    unknown_site = client.post(
        f"fleet/deployments/{dep_id}/telemetry",
        json={"site": "nonexistent_site", "latency_ms": 100.0},
    )
    assert unknown_site.status_code == 422

    missing_dep = client.get("fleet/deployments/fleet_deployment_missing")
    assert missing_dep.status_code == 404
