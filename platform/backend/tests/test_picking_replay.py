from copy import deepcopy

import pytest

from app.engines.picking_replay import CUTOFF, evaluate, freeze, replay


def test_historical_decision(api):
    response = api.get("/picking/replay")
    assert response.status_code == 200
    result = response.json()
    forecast = result["forecast"]
    assert result["forecast_sha256"] == "bbdb11f262a7eb11c10d2d06c84b6cc16461987822df0c846ccf66b228d20eb0"
    assert result["holdout_sha256"] == "298ed2dbd5f0a731f1fa66beac6fd04390979991ebc54b48d569d28409753dc1"
    assert result["selected"] == "bowl" and result["best_observed"] == ["plate"]
    assert result["hit"] is False
    assert [r["held_out_wins"] for r in result["rows"]] == [[4, 3], [0, 1], [2, 4]]
    assert [r["held_out_pairs"] for r in result["rows"]] == [17, 5, 8]
    assert sum(r["pairs"] for r in result["rows"]) == 23
    assert len({s["session"] for s in result["sessions"]}) == 53
    for s in result["sessions"]:
        assert set(s["attempts"]) == set(forecast["policies"])
    pair = result["next_pair"]
    assert pair["instruction"] == "place spoon into the bowl"
    assert all(a["success"] == 0 for a in pair["attempts"].values())


def test_outcome_reveal_cannot_change_choice():
    result = replay()
    forecast = result["forecast"]
    holdout = deepcopy([r for r in result["sessions"] if r["start"] >= CUTOFF])
    for row in holdout:
        for attempt in row["attempts"].values():
            attempt["success"] = 0
    tied = evaluate(forecast, holdout)
    assert tied["selected"] == "bowl"
    assert set(tied["best_observed"]) == {"bowl", "drawer", "plate"}
    assert tied["hit"] and tied["chance_hit"] == 1
    with pytest.raises(ValueError, match="later session"):
        freeze(holdout, forecast["policies"])
    with pytest.raises(ValueError, match="earlier session"):
        evaluate(forecast, result["sessions"])
