def test_deadline_gain_and_telemetry(api):
    def tick(**patch):
        return (
            api.post("wam/step", json={"session_id": "robot", **patch})
            .raise_for_status()
            .json()
        )

    with api.websocket_connect("/api/v1/wam/telemetry?session_id=robot") as ws:
        first = tick()
        assert ws.receive_json()["sha256"] == first["sha256"]
    assert first["latency_ms"] < 190 and first["sla_ok"]
    assert tick()["estimated_gain"] < first["estimated_gain"]
    assert tick(mode="slow_imagine_wam")["latency_ms"] == 810
    assert tick(heartbeat_ms=251)["safety_state"] == "SAFE_STOP_RECOVERY"


def test_hysteresis_and_braking(api):
    def tick(**patch):
        return api.post(
            "wam/step",
            json={
                "session_id": "cell",
                "state": {"position": 0, "velocity": 0},
                **patch,
            },
        ).json()

    assert tick(inject_ood_hallucination=True)["safety_state"] == "ASYNC_OOD_WARNING"
    warned = tick()
    assert (
        warned["async_verifier"]["ood_alert"]
        and warned["safety_state"] == "AA203_INVARIANT_OVERRIDE"
    )
    assert tick()["safety_state"] == "SAFE_STOP_RECOVERY"
    assert tick()["safety_state"] == "SAFE_STOP_RECOVERY"
    assert tick()["safety_state"] == "NOMINAL_FAST_WAM"
    braking = tick(state={"position": 3.1, "velocity": 0.7}, target_position=6)
    assert braking["shield_intervened"] and braking["applied_action"] == -0.5
    assert braking["applied_margin"] >= 0 > braking["proposed_margin"]
    broken = tick(state={"position": 5, "velocity": 2})
    assert (
        broken["applied_margin"] < 0 and broken["safety_state"] == "SAFE_STOP_RECOVERY"
    )
