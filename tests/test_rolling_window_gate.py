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


def test_committed_selection_has_real_validation_support_and_preserves_original_lock():
    from hotel_cancel.rolling_window_gate import ROOT
    from hotel_cancel.quality_gate import sha
    selection = json.loads((ROOT / "config/rolling-window-selection.json").read_text())
    evidence = ROOT / selection["validation_report_path"]
    assert sha(evidence) == selection["validation_report_sha256"]
    report = json.loads(evidence.read_text())
    assert report["holdout_evaluated"] is False
    assert report["mlflow_run_id"] == selection["validation_run_id"]
    assert choose_window(report["candidates"])["months"] == selection["months"] == 5
    assert sha(ROOT / "config/evaluation-lock.json") == "43f6cea7f2af1a773c42a4044b564e1078419074a1e7fbbfef0d230be7e4c01d"
