from datetime import UTC, datetime
from itertools import combinations, product

from app.engines.promotion import assess_promotion
from app.engines.promotion_replay import evaluate


def case(key, minutes, incumbent=None, candidate=None):
    return {"id": key, "minutes": minutes, "incumbent_failed": incumbent,
            "candidate_failed": candidate, "risk": .4, "loss_risk": .3}


def verdict(measured, total, allowed, limit):
    failures = sum(cand for _, cand in measured)
    losses = sum(not inc and cand for inc, cand in measured)
    remaining = total - len(measured)
    if failures > allowed or losses > limit:
        return "HOLD"
    if failures + remaining <= allowed and losses + remaining <= limit:
        return "RELEASE"
    return "PENDING"


def cheapest_certificate(cases, allowed, limit):
    # Independent oracle: enumerate experiment subsets and every compatible physical outcome.
    known = [(c["incumbent_failed"], c["candidate_failed"]) for c in cases
             if None not in (c["incumbent_failed"], c["candidate_failed"])]
    pending = [c for c in cases if None in (c["incumbent_failed"], c["candidate_failed"])]
    required = {c["id"] for c in pending if c["incumbent_failed"] != c["candidate_failed"]}
    best = float("inf")
    for count in range(1, len(pending) + 1):
        for subset in combinations(pending, count):
            if not required.issubset(c["id"] for c in subset):
                continue
            actual = [list(product(*[(False, True) if c[k] is None else [c[k]]
                                     for k in ("incumbent_failed", "candidate_failed")])) for c in subset]
            if any(verdict(known + list(outcomes), len(cases), allowed, limit) != "PENDING"
                   for outcomes in product(*actual)):
                best = min(best, sum(c["minutes"] for c in subset))
    return best


def test_planner_matches_exhaustive_physical_certificates():
    for inc, cand in product((None, True, False), repeat=2):
        for allowed, limit in product(range(3), repeat=2):
            cases = [case("open", 3, inc, cand), case("quick", 2), case("slow", 7)]
            board = assess_promotion(cases, allowed, limit)
            if board["state"] == "PENDING":
                assert board["plan"]["minutes"] == cheapest_certificate(cases, allowed, limit)
                if (inc is None) != (cand is None):
                    assert board["plan"]["case_ids"][0] == "open"


def test_floor_and_paired_loss_are_independent():
    cases = [case("win", 1, True, False), case("loss", 1, False, True),
             case("good", 1, False, False), case("bad", 1, True, True)]
    score = assess_promotion(cases, 2, 1)
    assert score["state"] == "RELEASE" and set(score["paired"]["counts"].values()) == {1}
    assert assess_promotion(cases, 2, 0)["state"] == "HOLD"
    assert assess_promotion(cases, 1, 1)["state"] == "HOLD"


def test_study_stops_on_incumbent_only_win_and_seals_evidence(api):
    spec = {"study_key": "promotion-1", "cell": "test", "gripper": "jaw", "incumbent": "old",
            "candidate": "new", "forecast_source": "test", "release_rule": {
                "allowed_failed_pairs": 1, "allowed_regressed_pairs": 0},
            "conditions": [{"setup": name, "minutes_per_trial": i + 1,
                            "incumbent_probability": .1, "candidate_probability": .6}
                           for i, name in enumerate(("bowl", "plate"))]}
    board = api.post("picking/studies", json=spec).json()
    sid = board["study"]["study_id"]
    url = "picking/studies/" + sid
    assert board["study"]["protocol_version"] == 3
    assert not next(x for x in api.get("picking/studies").json() if x["artifact"] == sid)["release_template"]
    assert board["next_trial"]["setup"] == "bowl"
    assert api.post("picking/studies", json={**spec, "release_rule": {"allowed_failed_pairs": 1}}).status_code == 409
    for expected in ("old", "new"):
        trial = board["next_trial"]
        assert trial["revision"] == expected
        data = {"measured_at": datetime.now(UTC).isoformat(), "operator": "fixture", "cycle_seconds": 1,
                "physical_run_ref": trial["trial_id"], "items_lifted": 1 if expected == "old" else 2, "intervened": False}
        response = api.post(url + "/trials/" + trial["trial_id"] + "/observation", json=data)
        assert response.status_code == 200, response.text
        board = response.json()
    assert board["next_trial"] is None
    sealed = api.post(url + "/decision").json()
    assert sealed["decision"]["state"] == "HOLD" and sealed["decision"]["failures"] <= 1
    assert sealed["decision"]["paired"]["outcomes"] == {"bowl": "candidate_losses", "plate": "unresolved"}
    assert len(sealed["observations"]) == 2
    assert api.get("picking/decisions/" + sealed["decision_id"]).json() == sealed
    cases = api.get("truthbench/picking-cases", params={"receipt": sealed["decision_id"]}).json()
    assert cases[0]["paired_outcome"] == "candidate_losses"


def test_archive_split_schedules_and_denominators(api):
    result = api.get("picking/promotion-replay")
    assert result.status_code == 200, result.text
    data = result.json()
    assert data["source_extract_sha256"] == "df68aae051e48810c59b4d1fc62c82ccb7ed373567111c2c31328079f8b4b9e5"
    assert data["forecast_sha256"] == "95d09584b01f70992a703aecbb0438bb7cad1c823d76a152fbe0e3a534f9af1f"
    assert data["joint_outcomes"] == {"candidate_wins": 2, "candidate_losses": 4, "both_fail": 47, "both_pass": 2}
    assert data["hindsight_pairs"] == 32
    assert data["first_hits"] == {"WorldOS": 10, "Frozen gap": 10, "Checklist": 9}
    support = data["field_support"]
    assert support["evaluation_observations"] == 55
    assert support["evaluation_sites"] == ["frodobots", "ut austin"]
    assert support["outcomes"]["candidate_success"]["count"] == 4
    assert support["outcomes"]["incumbent_only_regression"]["count"] == 4
    assert support["outcomes"]["shared_failure"]["count"] == 47
    assert support["outcomes"]["tie"]["count"] == 49
    assert support["claim_unknown_reasons"]
    support = data["next_experiments"]["support_candidate"]
    assert support["site"] in data["field_support"]["evaluation_sites"]
    assert support["condition"] is not None
    assert support["site"] + " " + support["condition"]
    selected_support = next(item for item in data["field_support"]["least_supported_strata"]
                            if item["site"] == support["site"] and item["condition"] == support["condition"])
    assert selected_support["observations"] == min(
        item["observations"] for item in data["field_support"]["least_supported_strata"]
    )
    assert data["next_experiments"]["decision_candidates"]
    intent = api.post("picking/promotion-intent", json={
        "objective": "improve_field_support", "budget_pairs": 2, "operator": "fixture",
    })
    assert intent.status_code == 200, intent.text
    assert intent.json()["selected"]["site"] == support["site"]
    assert api.post("picking/promotion-intent", json={
        "objective": "resolve_job_decision", "budget_pairs": 2, "operator": "fixture",
        "panel_index": 999,
    }).status_code == 422
    rows = data["sessions"]
    assert rows and data["panels"]
    calibration = set(data["forecast"]["calibration"])
    holdout = [sid for p in data["panels"] for sid in p["sessions"]]
    partition = list(calibration) + holdout + data["tails"] + data["embargo"]
    assert len(set(partition)) == len(partition) == len(rows)
    ids = {r["session"] for r in rows}
    assert set(partition) == ids
    old = api.get("picking/replay").json()["sessions"] + api.get("picking/site-transfer").json()["sessions"]
    assert not ids.intersection(r["session"] for r in old)
    by_id = {r["session"]: r for r in rows}
    inc, cand = data["policies"]
    cutoff = max(datetime.fromisoformat(by_id[i]["end"]) for i in calibration)
    for p in data["panels"]:
        source = [by_id[i] for i in p["sessions"]]
        assert len(source) == 5 and {r["site"] for r in source} == {p["site"]}
        assert all(datetime.fromisoformat(r["start"]) >= cutoff for r in source)
        successes = sum(r["attempts"][cand]["success"] for r in source)
        lost = sum(r["attempts"][inc]["success"] > r["attempts"][cand]["success"] for r in source)
        assert p["counts"]["candidate_losses"] == lost and sum(p["counts"].values()) == 5
        assert p["reference"] == ("RELEASE" if successes >= 3 and lost <= 1 else "HOLD")
        for trace in p["runs"].values():
            assert trace[-1]["state"] == p["reference"]
            chosen = [s["next_session"] for s in trace[:-1]]
            assert len(chosen) == len(set(chosen)) and set(chosen) <= set(p["sessions"])
            assert len(chosen) >= p["hindsight"]["pairs"]
            if len(chosen) == p["hindsight"]["pairs"]:
                assert chosen[0] in p["hindsight"]["eligible_first_sessions"]
    assert all(s["spent_pairs"] <= s["budget"] * len(data["panels"]) for s in data["scores"])
    assert all(s["release_jobs"] + s["hold_jobs"] == len(data["panels"]) for s in data["scores"])
    changed_rows = [r if r["session"] in calibration else {**r, "attempts": {
        p: {**attempt, "success": 1 - attempt["success"]} for p, attempt in r["attempts"].items()}}
        for r in rows]
    changed = evaluate({"sessions": changed_rows, "policies": data["policies"]})
    assert changed["forecast_sha256"] == data["forecast_sha256"]
    for a, b in zip(data["panels"], changed["panels"], strict=True):
        assert all(a["runs"][name][0]["next_session"] == b["runs"][name][0]["next_session"] for name in a["runs"])
