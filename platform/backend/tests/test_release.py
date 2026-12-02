from datetime import UTC, datetime
from itertools import combinations, product

from app.engines.release import assess
from app.engines.release_benchmark import run_strategy


def case(name, risk, minutes):
    return {"id": name, "risk": risk, "gap": 0.0, "minutes": minutes,
            "failed": None, "candidate_failed": None}


def test_minimum_cost_path_matches_exhaustive_search():
    for partial in (None, False, True):
        cases = [case("short", .9, 1), case("long", .5, 4), case("medium", .1, 2)]
        cases[0]["candidate_failed"] = partial
        for allowed in range(3):
            feasible = []
            for size in range(1, 4):
                for subset in combinations(range(3), size):
                    for outcomes in product((False, True), repeat=size):
                        if 0 in subset and partial is not None and outcomes[subset.index(0)] != partial:
                            continue
                        failures = sum(outcomes)
                        if failures > allowed or failures + 3 - size <= allowed:
                            feasible.append(sum(cases[i]["minutes"] for i in subset))
            decision = assess(cases, allowed)
            assert decision["plan"]["minutes"] == min(feasible)


def test_freeze_rule_and_pair_cost_coverage(api):
    path = "picking/studies"
    payload = dict(study_key="finite", cell="cell", gripper="g", incumbent="old",
                   candidate="new", forecast_source="f", release_rule={"allowed_failed_pairs": 0},
                   conditions=[dict(setup="carton", incumbent_probability=.2,
                                    candidate_probability=.1, minutes_per_trial=3)])
    board = api.post(path, json=payload).raise_for_status().json()
    assert board["release_decision"]["state"] == "PENDING"
    assert board["release_decision"]["plan"]["minutes"] == 6
    assert api.post(path, json={**payload, "release_rule": None}).status_code == 409
    seal_url = f"{path}/{board['study']['study_id']}/decision"
    initial = api.post(seal_url).raise_for_status().json()
    assert initial["decision"]["state"] == "PENDING" and initial["observations"] == {}
    assert api.post(seal_url).json() == initial
    url = f"{path}/{board['study']['study_id']}/trials"
    for index in range(2):
        trial = board["next_trial"]
        obs = dict(physical_run_ref=str(index), operator="op", measured_at=datetime.now(UTC).isoformat(),
                   items_lifted=1, cycle_seconds=3, intervened=index == 1, reset_seconds=2)
        if index == 1:
            obs["inference_usd"] = 0
        board = api.post(f"{url}/{trial['trial_id']}/observation", json=obs).raise_for_status().json()
        if index == 0:
            assert board["release_decision"]["plan"]["minutes"] == 3
    result = board["release_decision"]
    assert result["state"] == "HOLD" and result["failures"] == result["upper"] == 1
    assert board["next_trial"] is None
    assert result["measured_costs"]["reset_seconds"] == {"total": 4, "reported": 2}
    assert result["measured_costs"]["inference_usd"] == {"total": None, "reported": 1}
    assert result["seconds_to_latest_measurement"] >= 0
    final = api.post(seal_url).raise_for_status().json()
    assert final["decision"]["state"] == "HOLD" and len(final["observations"]) == 2
    assert final["rule"]["miss_cost"] == 10 and final["decision_delay_seconds"] >= 0
    assert api.get("picking/decisions/" + initial["decision_id"]).json() == initial
    params = {"receipt": final["decision_id"]}
    case, = api.get("truthbench/picking-cases", params=params).raise_for_status().json()
    assert case["candidate_observation"]["physical_run_ref"] == "1"
    path = "flywheel/picking/" + case["trial"]
    assert api.post(path, params={"receipt": initial["decision_id"]}).status_code == 404
    chain = api.post(path, params=params).raise_for_status().json()
    assert chain["job_regression"]["failed_on_observation"]
    assert chain["job_regression"]["passed_on_nominal_control"]
    assert chain["source_decision"] == "HOLD" and not chain["hardware_repair_verified"]
    assert api.get("picking/decisions/" + final["decision_id"]).json() == final


def test_terminal_bounds_and_budget_comparison(api):
    cases = [case("a", .9, 1), case("b", .3, 1), case("c", .1, 1)]
    calls = []
    def reveal(key):
        assert key not in calls
        calls.append(key)
        return False
    trace = run_strategy(cases, reveal, "WorldOS", 1)
    assert trace[-1]["state"] == "RELEASE" and len(calls) == 2
    assert trace[0]["next_session"] == calls[0]
    report = api.get("picking/release-benchmark").raise_for_status().json()
    assert len(report["panels"]) == 6 and report["unused_sessions"] == 0
    for score in report["scores"]:
        assert score["spent_pairs"] <= len(report["panels"]) * score["budget_pairs"]
        if score["budget_pairs"] == 5:
            assert score["conclusive"] == 6 and score["loss"] == 0
    for panel in report["panels"]:
        for history in panel["runs"].values():
            assert history[-1]["state"] == panel["oracle"]
            assert len({s["next_session"] for s in history[:-1]}) == len(history) - 1


def test_site_transfer_uses_disjoint_panels_and_accounts_for_every_session(api):
    reference = api.get("picking/replay").raise_for_status().json()
    report = api.get("picking/site-transfer").raise_for_status().json()
    assert report["forecast_sha256"] == reference["forecast_sha256"]
    sessions = {r["session"]: r for r in report["sessions"]}
    assert len(sessions) == len(report["sessions"]) == 53
    assert sessions.keys().isdisjoint(s["session"] for s in reference["sessions"])
    accounted = []
    for site in report["sites"]:
        ids = [sid for panel in site["panels"] for sid in panel["sessions"]]
        ids.extend(site["unused_sessions"])
        expected = sorted((sid for sid, r in sessions.items() if r["site"] == site["site"]),
                          key=lambda sid: (sessions[sid]["start"], sid))
        assert ids == expected and site["eligible"] == len(ids)
        accounted.extend(ids)
        for panel in site["panels"]:
            assert len(panel["sessions"]) == 5
            failures = sum(1 - sessions[sid]["attempts"]["pi0_fast_droid"]["success"]
                           for sid in panel["sessions"])
            assert panel["observed_failures"] == failures
            assert panel["oracle"] == ("HOLD" if failures > 1 else "RELEASE")
    assert len(accounted) == len(set(accounted)) == len(sessions)
    assert (report["release_count"], report["hold_count"]) == (0, 9)
    spent = {s["strategy"]: s["spent_pairs"] for s in report["scores"] if s["budget_pairs"] == 5}
    assert spent == {"WorldOS": 34, "Checklist": 34, "Frozen gap": 36}
