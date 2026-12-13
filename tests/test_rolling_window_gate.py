import json

import pandas as pd
import pytest

from hotel_cancel.rolling_window_gate import load_plan, masks_for_fold, choose_window, boundary_margin


def test_protocol_changes_rejected(tmp_path):
    from hotel_cancel.rolling_window_gate import PLAN_PATH
    changed = json.loads(PLAN_PATH.read_text())
    changed["window_months"].append(2)
    path = tmp_path / "plan.json"
    path.write_text(json.dumps(changed))
    with pytest.raises(ValueError, match="protocol changed"):
        load_plan(path)


def test_windows_are_past_only_and_late_labels_abort_whole_cohort():
    fold = load_plan()["folds"][0]
    bk = pd.DataFrame({"arrival": pd.to_datetime(["2016-03-01", "2016-05-31", "2016-06-01",
                                                 "2016-07-01", "2016-08-31", "2017-01-01"]),
                       "hotel": ["City Hotel", "Resort Hotel", "City Hotel", "City Hotel", "Resort Hotel", "City Hotel"]})
    outcome = pd.DataFrame({"status_date": bk.arrival + pd.Timedelta(days=1)})
    train, valid, start = masks_for_fold(bk, outcome, fold, 3, minimum_rows=1)
    assert start == "2016-03-01"
    assert train.tolist() == [True, True, False, False, False, False]
    assert valid.tolist() == [False, False, False, True, True, False]
    outcome.loc[1, "status_date"] = pd.Timestamp("2016-07-01")
    with pytest.raises(ValueError, match="Unmatured"):
        masks_for_fold(bk, outcome, fold, 3, minimum_rows=1)


def test_selection_uses_all_hotels_and_prespecified_tie_break():
    failed = {"months": 3, "minimum_margin": 10, "hotels": {"City Hotel": {"gate": "PASS"}, "Resort Hotel": {"gate": "FAIL"}}}
    six = {"months": 6, "minimum_margin": 0.02, "hotels": {h: {"gate": "PASS"} for h in ("City Hotel", "Resort Hotel")}}
    twelve = {**six, "months": 12}
    assert choose_window([failed]) is None
    assert choose_window([failed, six, twelve]) is twelve
    limits = {"hotel": {"min_auprc": 0.7, "ratio_band": [0.85, 1.15], "max_ece": 0.1}}
    assert boundary_margin({"hotel": {"auprc": 0.8, "expected_observed_ratio": 0.7, "ece": 0.05}}, limits) < 0
