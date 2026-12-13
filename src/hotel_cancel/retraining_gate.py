"""One precommitted expanding-window candidate; validation precedes holdout scoring."""

import argparse
from importlib.metadata import version
import json
from pathlib import Path
import subprocess

import pandas as pd

from hotel_cancel.config import load_config
from hotel_cancel.data import load_bookings, separate_outcome
from hotel_cancel.features import select_top_agents
from hotel_cancel.model import fit, model_parameters, save_model
from hotel_cancel.quality_gate import assess, plot_reliability, prepare, sha, verify_identity

ROOT = Path(__file__).resolve().parents[2]
PLAN_SHA256 = "65239156d328a8f5e9ebcb87a6d746e54227f1fb9cc806d09cfdd0d9823a7162"
LEARNER_SHA256 = "af8f7b2ec3eb4014f0ed0a18bba61dd249395048c27cd8e7c81f99e95447d52f"


def load_plan(path):
    if sha(path) != PLAN_SHA256 or sha(ROOT / "src/hotel_cancel/model.py") != LEARNER_SHA256:
        raise ValueError("Prespecified plan or supplied learner changed; do not tune this experiment")
    return json.loads(Path(path).read_text())


def window_masks(bookings, outcomes, plan):
    """Use complete arrival cohorts; abort rather than remove late-status rows."""
    if not bookings.index.equals(outcomes.index):
        raise ValueError("Outcome rows must align with booking rows")
    dates = bookings.arrival
    train = dates.ge(plan["train_start"]) & dates.lt(plan["train_end"])
    valid = dates.ge(plan["validation_start"]) & dates.lt(plan["validation_end"])
    test = dates.ge(plan["holdout_start"]) & dates.lt(plan["holdout_end"])
    for mask, cutoff in [(train, plan["fit_as_of"]), (valid, plan["validation_as_of"])]:
        if not mask.any() or not outcomes.loc[mask, "status_date"].lt(pd.Timestamp(cutoff)).all():
            raise ValueError("Empty cohort or unmatured outcome: stop; do not drop rows or move the window")
    if (train & valid | train & test | valid & test).any():
        raise ValueError("Candidate windows overlap")
    if not (pd.Timestamp(plan["train_end"]) < pd.Timestamp(plan["fit_as_of"])
            <= pd.Timestamp(plan["validation_start"]) < pd.Timestamp(plan["validation_end"])
            < pd.Timestamp(plan["validation_as_of"]) <= pd.Timestamp(plan["holdout_start"])):
        raise ValueError("Candidate windows need forward ordering and maturity gaps")
    return {"train": train, "validation": valid, "test": test}


def score_by_hotel(model, X, y, bookings, mask, thresholds):
    p = pd.Series(model.predict_proba(X.loc[mask])[:, 1], index=X.index[mask])
    scores, tables = {}, {}
    for hotel, limits in thresholds.items():
        selected = bookings.loc[mask, "hotel"].astype(str).eq(hotel)
        scores[hotel], tables[hotel] = assess(y.loc[mask].loc[selected], p.loc[selected], **limits)
    return scores, tables


def evaluate(model, X, y, bookings, masks, thresholds):
    """No candidate holdout inference unless both hotels pass validation."""
    validation, _ = score_by_hotel(model, X, y, bookings, masks["validation"], thresholds)
    result = {"validation": validation, "holdout_evaluated": False, "status": "VALIDATION_FAIL"}
    if not all(score["gate"] == "PASS" for score in validation.values()):
        return result, None
    hotels, tables = score_by_hotel(model, X, y, bookings, masks["test"], thresholds)
    result.update(holdout_evaluated=True, hotels=hotels,
                  status="PASS" if all(score["gate"] == "PASS" for score in hotels.values()) else "FAIL")
    return result, tables


def source_state():
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=ROOT, text=True).strip()
    return {"commit": git("rev-parse", "HEAD"), "tracked_dirty": bool(git("diff", "HEAD", "--name-only"))}


def run(output, plan_path=None, lock_path=None):
    import mlflow

    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    for name in ("report.json", "reliability.csv", "reliability.png", "booking_model.joblib"):
        (output / name).unlink(missing_ok=True)
    plan_path = Path(plan_path or ROOT / "config/retraining-plan.json")
    lock_path = Path(lock_path or ROOT / "config/evaluation-lock.json")
    store = ROOT / "artifacts/entry2-retraining"
    store.mkdir(parents=True, exist_ok=True)
    mlflow.set_tracking_uri("sqlite:///" + str(store / "mlflow.db"))
    mlflow.set_experiment("task19-entry2-prespecified-retraining")
    report = {"status": "ERROR", "holdout_evaluated": False, "production_authorized": False}
    with mlflow.start_run(run_name="same learner - second summer window") as tracked:
        report["mlflow_run_id"] = tracked.info.run_id
        try:
            plan = load_plan(plan_path)
            config = load_config()
            lock = json.loads(lock_path.read_text())
            state = source_state()
            if state["tracked_dirty"]:
                raise ValueError("Commit the implementation before running the experiment")
            bk, X, y, reference_masks, identity = prepare(config)
            verify_identity(identity, lock["identity"])
            if plan["seed"] != config["seed"] or set(lock["thresholds"]) != set(config["hotels"]):
                raise ValueError("Seed or both-hotel scope changed")
            _, outcomes = separate_outcome(load_bookings(config, use_cache=False))
            masks = window_masks(bk, outcomes, plan)
            if not masks["test"].equals(reference_masks["test"]):
                raise ValueError("Frozen holdout rows changed")
            report.update(
                plan=plan, plan_sha256=sha(plan_path), source=state, identity=identity,
                identity_verified=True, lock_sha256=sha(lock_path), thresholds=lock["thresholds"],
                model_parameters=model_parameters(config["seed"]),
                cohort_counts={k: int(v.sum()) for k, v in masks.items()},
                training_latest_status=str(outcomes.loc[masks["train"], "status_date"].max()),
                validation_latest_status=str(outcomes.loc[masks["validation"], "status_date"].max()),
                selected_on_holdout=False, historical_holdout_already_exposed=True,
                packages={p: version(p) for p in ("lightgbm", "pandas", "numpy", "scikit-learn", "mlflow")},
                source_sha256={p.name: sha(p) for p in (ROOT / "src/hotel_cancel").glob("*.py")},
            )
            mlflow.set_tags({"git_commit": state["commit"], "production_authorized": "false",
                             "historical_holdout_already_exposed": "true"})
            mlflow.log_params({**{k: str(v) for k, v in model_parameters(config["seed"]).items()},
                               "train_start": plan["train_start"], "train_end": plan["train_end"],
                               "validation_start": plan["validation_start"], "validation_end": plan["validation_end"],
                               "raw_sha256": identity["raw_sha256"], "holdout_sha256": identity["holdout_sha256"],
                               "plan_sha256": sha(plan_path), "lock_sha256": sha(lock_path)})
            for path in (plan_path, lock_path, ROOT / "docs/decisions/0019-prespecified-retraining-window.md"):
                mlflow.log_artifact(str(path), "decision")
            for path in (ROOT / "src/hotel_cancel").glob("*.py"):
                mlflow.log_artifact(str(path), "source")
            model = fit(list(X.columns), masks["train"], X, y, seed=config["seed"])
            result, tables = evaluate(model, X, y, bk, masks, lock["thresholds"])
            report.update(result)
            save_model(model, output / "booking_model.joblib",
                       top_agents=select_top_agents(bk, reference_masks["train"]), feature_columns=list(X.columns))
            report["candidate_artifact_sha256"] = sha(output / "booking_model.joblib")
            mlflow.log_artifact(str(output / "booking_model.joblib"), "candidate")
            for phase in ("validation", "hotels"):
                for hotel, scores in report.get(phase, {}).items():
                    mlflow.log_metrics({f"{phase}.{hotel.replace(' ', '_')}.{k}": float(v)
                                        for k, v in scores.items() if isinstance(v, (int, float))})
            if tables:
                pd.DataFrame([{"hotel": hotel, **row} for hotel, rows in tables.items() for row in rows]).to_csv(
                    output / "reliability.csv", index=False)
                plot_reliability(tables, output)
            code = 0 if report["status"] == "PASS" else 1
        except Exception as error:
            report.update(status="ERROR", error_type=type(error).__name__, error=str(error))
            code = 2
        mlflow.set_tag("gate_status", report["status"])
        (output / "report.json").write_text(json.dumps(report, indent=2, allow_nan=False) + "\n")
        mlflow.log_artifact(str(output / "report.json"), "evaluation")
        for name in ("reliability.csv", "reliability.png"):
            if (output / name).exists():
                mlflow.log_artifact(str(output / name), "evaluation")
        if code:
            mlflow.set_tag("failure_preserved", "true")
    return code, report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "artifacts/ci/retraining-gate")
    args = parser.parse_args()
    code, report = run(args.output)
    print(json.dumps({k: report[k] for k in ("status", "mlflow_run_id", "holdout_evaluated")}, indent=2))
    print(json.dumps(report.get("validation", report.get("error")), indent=2))
    if report.get("hotels"):
        print(json.dumps(report["hotels"], indent=2))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
