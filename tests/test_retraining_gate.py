import json

import numpy as np
import pandas as pd
import pytest

from hotel_cancel.retraining_gate import ROOT, evaluate, load_plan, window_masks


def test_original_plan_and_learner_bound_before_fit(tmp_path):
    plan = load_plan(ROOT / "config/retraining-plan.json")
    plan["train_end"] = "2016-12-01"
    path = tmp_path / "plan.json"
    path.write_text(json.dumps(plan))
    with pytest.raises(ValueError, match="Prespecified"):
        load_plan(path)


def test_maturity_checks_complete_cohorts_and_no_holdout_overlap():
    plan = load_plan(ROOT / "config/retraining-plan.json")
    bookings = pd.DataFrame({"arrival": pd.to_datetime(["2016-08-31", "2016-09-01", "2016-10-01",
                                                        "2016-11-30", "2016-12-01", "2017-01-01"])})
    outcomes = pd.DataFrame({"status_date": bookings.arrival + pd.Timedelta(days=1)})
    masks = window_masks(bookings, outcomes, plan)
    assert masks["train"].tolist() == [True, False, False, False, False, False]
    assert masks["validation"].tolist() == [False, False, True, True, False, False]
    assert masks["test"].tolist() == [False, False, False, False, False, True]
    outcomes.loc[0, "status_date"] = pd.Timestamp("2016-10-01")
    with pytest.raises(ValueError, match="unmatured"):
        window_masks(bookings, outcomes, plan)
    outcomes.loc[0, "status_date"] = pd.Timestamp("2016-09-01")
    outcomes.loc[3, "status_date"] = pd.Timestamp("2017-01-01")
    with pytest.raises(ValueError, match="unmatured"):
        window_masks(bookings, outcomes, plan)


@pytest.mark.parametrize("validation_p,test_p,expected,calls", [
    ([0, 0.1, 0, 0.1], [0, 1, 0, 1], "VALIDATION_FAIL", 1),
    ([0, 1, 0, 1], [0, 1, 0, 0.1], "FAIL", 2),
    ([0, 1, 0, 1], [0, 1, 0, 1], "PASS", 2),
])
def test_candidate_never_predicts_holdout_after_validation_failure(validation_p, test_p, expected, calls):
    X = pd.DataFrame({"feature": range(8)})
    y = pd.Series([0, 1] * 4)
    bookings = pd.DataFrame({"hotel": ["City Hotel"] * 2 + ["Resort Hotel"] * 2
                            + ["City Hotel"] * 2 + ["Resort Hotel"] * 2})
    masks = {"validation": pd.Series([True] * 4 + [False] * 4),
             "test": pd.Series([False] * 4 + [True] * 4)}
    limits = {h: {"min_auprc": 0.7, "ratio_band": [0.85, 1.15], "max_ece": 0.1}
              for h in ("City Hotel", "Resort Hotel")}

    class Model:
        seen = []

        def predict_proba(self, frame):
            self.seen.append(frame.index.tolist())
            if len(self.seen) == 2:
                assert expected != "VALIDATION_FAIL", "Holdout must remain unscored"
            p = np.array(validation_p if frame.index[0] == 0 else test_p)
            return np.column_stack([1 - p, p])

    model = Model()
    result, tables = evaluate(model, X, y, bookings, masks, limits)
    assert result["status"] == expected
    assert len(model.seen) == calls
    assert result["holdout_evaluated"] == (calls == 2)
    assert (tables is None) == (calls == 1)


def test_retraining_ci_preserves_nonzero_gate_and_has_no_publication():
    import yaml

    makefile = (ROOT / "Makefile").read_text()
    recipe = makefile.split("retraining-ci:\n", 1)[1].split("\n\n", 1)[0]
    assert recipe.index("lint") < recipe.index("test") < recipe.index("data-check") < recipe.index("retraining-gate")
    assert "build" not in recipe and "publish" not in recipe
    workflow = yaml.load((ROOT / ".github/workflows/entry2-retraining.yml").read_text(), Loader=yaml.BaseLoader)
    job = workflow["jobs"]["strict-retraining"]
    assert "continue-on-error" not in job
    step = next(s for s in job["steps"] if s.get("run") == "make retraining-ci")
    assert "continue-on-error" not in step
    uploads = next(s for s in job["steps"] if "upload-artifact" in s.get("uses", ""))
    assert "joblib" not in uploads["with"]["path"] and "mlflow.db" not in uploads["with"]["path"]
