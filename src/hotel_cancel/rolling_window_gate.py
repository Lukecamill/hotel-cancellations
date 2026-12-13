"""Precommitted window selection on 2016 only; final 2017 assessment is a separate step."""

import argparse
from importlib.metadata import version
import json
from pathlib import Path
import tempfile

import pandas as pd

from hotel_cancel.config import load_config
from hotel_cancel.data import load_bookings, separate_outcome
from hotel_cancel.features import build_features, select_top_agents
from hotel_cancel.model import fit, model_parameters, save_model
from hotel_cancel.quality_gate import assess, plot_reliability, prepare, sha, verify_identity
from hotel_cancel.retraining_gate import source_state

ROOT = Path(__file__).resolve().parents[2]
PLAN_PATH = ROOT / "config/window-refinement-plan.json"
PLAN_SHA256 = "bb8ce7701fae0d568e07fca036bf33a46a613b16eec9fa749b5840e684ac7a1d"


def load_plan(path=PLAN_PATH):
    if sha(path) != PLAN_SHA256:
        raise ValueError("Rolling-window protocol changed after prespecification")
    plan = json.loads(Path(path).read_text())
    if sha(ROOT / "src/hotel_cancel/model.py") != plan["learner_source_sha256"]:
        raise ValueError("Supplied learner changed")
    return plan


def masks_for_fold(bookings, outcomes, fold, months, *, minimum_rows):
    """Complete cohorts, fixed one-month gaps, no outcome-based row removal."""
    if not outcomes.index.equals(bookings.index):
        raise ValueError("Booking and outcome rows must align")
    end = pd.Timestamp(fold["train_end"])
    start = max(pd.Timestamp("2015-07-01"), end - pd.DateOffset(months=months)) if months else pd.Timestamp("2015-07-01")
    train = bookings.arrival.ge(start) & bookings.arrival.lt(end)
    valid = bookings.arrival.ge(fold["validation_start"]) & bookings.arrival.lt(fold["validation_end"])
    if not (end < pd.Timestamp(fold["fit_as_of"]) <= pd.Timestamp(fold["validation_start"])
            < pd.Timestamp(fold["validation_end"]) < pd.Timestamp(fold["validation_as_of"])
            <= pd.Timestamp("2017-01-01")):
        raise ValueError("Fold is not strictly before the frozen holdout with maturity gaps")
    if (train & valid).any() or not valid.any():
        raise ValueError("Training/validation overlap or empty validation")
    for mask, cutoff in [(train, fold["fit_as_of"]), (valid, fold["validation_as_of"])]:
        if not outcomes.loc[mask, "status_date"].lt(pd.Timestamp(cutoff)).all():
            raise ValueError("Unmatured cohort: do not remove rows or move the boundary")
    counts = bookings.loc[train, "hotel"].astype(str).value_counts()
    if any(counts.get(hotel, 0) < minimum_rows for hotel in ("City Hotel", "Resort Hotel")):
        raise ValueError("Insufficient training rows for either hotel")
    return train, valid, str(start.date())


def score_frame(frame, thresholds):
    scores, tables = {}, {}
    for hotel, limits in thresholds.items():
        selected = frame.loc[frame.hotel.eq(hotel)]
        scores[hotel], tables[hotel] = assess(selected.y, selected.p, **limits)
    return scores, tables


def boundary_margin(scores, thresholds):
    values = []
    for hotel, limits in thresholds.items():
        score = scores[hotel]
        if score["auprc"] is None or score["expected_observed_ratio"] is None:
            return -1.0
        values.extend((score["auprc"] - limits["min_auprc"],
                       score["expected_observed_ratio"] - limits["ratio_band"][0],
                       limits["ratio_band"][1] - score["expected_observed_ratio"],
                       limits["max_ece"] - score["ece"]))
    return float(min(values))


def choose_window(candidates):
    eligible = [r for r in candidates if all(v["gate"] == "PASS" for v in r["hotels"].values())]
    return max(eligible, key=lambda r: (r["minimum_margin"], r["months"] or 1000)) if eligible else None


def get_data(plan):
    config = load_config()
    bk, X, y, masks, identity = prepare(config)
    lock_path = ROOT / "config/evaluation-lock.json"
    lock = json.loads(lock_path.read_text())
    verify_identity(identity, lock["identity"])
    if identity["holdout_sha256"] != plan["holdout_source_sha256"] or config["seed"] != plan["seed"]:
        raise ValueError("Frozen holdout or seed differs")
    _, outcomes = separate_outcome(load_bookings(config, use_cache=False))
    return config, bk, X, y, masks, identity, lock, outcomes


def setup_tracking():
    import mlflow
    store = ROOT / "artifacts/entry2-window-selection"
    store.mkdir(parents=True, exist_ok=True)
    mlflow.set_tracking_uri("sqlite:///" + str(store / "mlflow.db"))
    mlflow.set_experiment("task19-entry2-validation-only-windows")
    return mlflow


def log_common(mlflow, plan, identity, state):
    mlflow.set_tags({"git_commit": state["commit"], "production_authorized": "false",
                     "historical_holdout_already_exposed": "true"})
    mlflow.log_params({"plan_sha256": sha(PLAN_PATH), "raw_sha256": identity["raw_sha256"],
                       "holdout_sha256": identity["holdout_sha256"],
                       "lock_sha256": sha(ROOT / "config/evaluation-lock.json"),
                       **{k: str(v) for k, v in model_parameters(plan["seed"]).items()}})
    for path in (PLAN_PATH, ROOT / "config/evaluation-lock.json",
                 ROOT / "docs/decisions/0020-validation-only-window-selection.md",
                 ROOT / "docs/decisions/0021-validation-informed-window-refinement.md"):
        mlflow.log_artifact(str(path), "protocol")
    for path in (ROOT / "src/hotel_cancel").glob("*.py"):
        mlflow.log_artifact(str(path), "source")


def validate(output):
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    for name in ("report.json", "selection.json", "validation.csv"):
        (output / name).unlink(missing_ok=True)
    mlflow = setup_tracking()
    with mlflow.start_run(run_name="fixed grid - 2016 validation only") as parent:
        report = {"status": "ERROR", "holdout_evaluated": False, "mlflow_run_id": parent.info.run_id}
        try:
            plan = load_plan()
            state = source_state()
            if state["tracked_dirty"]:
                raise ValueError("Commit implementation before validation")
            config, bk, _, y, _, identity, lock, outcomes = get_data(plan)
            log_common(mlflow, plan, identity, state)
            candidates = []
            frames = []
            with tempfile.TemporaryDirectory() as temp:
                for months in plan["window_months"]:
                    label = str(months) if months else "expanding"
                    predictions, folds = [], []
                    for fold in plan["folds"]:
                        train, valid, start = masks_for_fold(
                            bk, outcomes, fold, months, minimum_rows=plan["minimum_training_rows_per_hotel"])
                        agents = select_top_agents(bk, train)
                        X = build_features(bk, agents)
                        with mlflow.start_run(run_name=f"{label} months - {fold['id']}", nested=True) as child:
                            log_common(mlflow, plan, identity, state)
                            mlflow.log_params({"months": label, "fold": fold["id"], "train_start": start,
                                               "train_end": fold["train_end"], "train_rows": int(train.sum())})
                            model = fit(list(X.columns), train, X, y, seed=config["seed"])
                            p = model.predict_proba(X.loc[valid])[:, 1]
                            frame = pd.DataFrame({"row": bk.index[valid], "hotel": bk.loc[valid, "hotel"].astype(str),
                                                  "y": y.loc[valid], "p": p})
                            scores, _ = score_frame(frame, lock["thresholds"])
                            detail = {"fold": fold["id"], "run_id": child.info.run_id,
                                      "train_start": start, "train_end": fold["train_end"],
                                      "train_rows": int(train.sum()), "validation_rows": int(valid.sum()),
                                      "latest_training_status": str(outcomes.loc[train, "status_date"].max()),
                                      "latest_validation_status": str(outcomes.loc[valid, "status_date"].max()),
                                      "hotels": scores}
                            mlflow.log_dict(detail, "validation.json")
                            for hotel, score in scores.items():
                                mlflow.log_metrics({hotel.replace(" ", "_") + "." + k: float(v)
                                                    for k, v in score.items() if isinstance(v, (int, float))})
                            model_path = Path(temp) / "booking_model.joblib"
                            save_model(model, model_path, top_agents=agents, feature_columns=list(X.columns))
                            mlflow.log_artifact(str(model_path), "model")
                            predictions.append(frame)
                            folds.append(detail)
                    pooled = pd.concat(predictions)
                    if not pooled.row.is_unique or bk.loc[pooled.row, "arrival"].ge(plan["holdout_start"]).any():
                        raise ValueError("Repeated validation rows or holdout exposure in selection")
                    scores, _ = score_frame(pooled, lock["thresholds"])
                    candidates.append({"months": months, "label": label, "hotels": scores,
                                       "minimum_margin": boundary_margin(scores, lock["thresholds"]), "folds": folds})
                    frames.append(pooled.assign(window=label))
            winner = choose_window(candidates)
            selection = {"plan_sha256": sha(PLAN_PATH), "lock_sha256": sha(ROOT / "config/evaluation-lock.json"),
                         "validation_run_id": parent.info.run_id, "validation_source_commit": state["commit"],
                         "status": "SELECTED" if winner else "NO_ELIGIBLE_WINDOW",
                         "months": winner["months"] if winner else None,
                         "label": winner["label"] if winner else None,
                         "selection_uses_2017_predictions": False}
            report.update(status=selection["status"], source=state, identity=identity, plan=plan,
                          thresholds=lock["thresholds"], candidates=candidates, selection=selection,
                          packages={p: version(p) for p in ("lightgbm", "pandas", "numpy", "scikit-learn", "mlflow")})
            (output / "selection.json").write_text(json.dumps(selection, indent=2) + "\n")
            pd.concat(frames).to_csv(output / "validation.csv", index=False)
        except Exception as error:
            report.update(status="ERROR", error_type=type(error).__name__, error=str(error))
        (output / "report.json").write_text(json.dumps(report, indent=2, allow_nan=False) + "\n")
        mlflow.log_artifact(str(output / "report.json"), "validation")
        mlflow.set_tag("selection_status", report["status"])
    return (0 if report["status"] == "SELECTED" else 1), report


def final(output, selection_path):
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    for name in ("report.json", "booking_model.joblib", "reliability.csv", "reliability.png"):
        (output / name).unlink(missing_ok=True)
    mlflow = setup_tracking()
    with mlflow.start_run(run_name="selected window - frozen 2017 assessment") as tracked:
        report = {"status": "ERROR", "holdout_evaluated": False, "production_authorized": False,
                  "mlflow_run_id": tracked.info.run_id}
        try:
            state = source_state()
            if state["tracked_dirty"]:
                raise ValueError("Commit the validation selection before final fitting")
            plan = load_plan()
            selection = json.loads(Path(selection_path).read_text())
            if (selection["status"] != "SELECTED" or selection["plan_sha256"] != sha(PLAN_PATH)
                    or selection["lock_sha256"] != sha(ROOT / "config/evaluation-lock.json")
                    or selection["selection_uses_2017_predictions"] is not False):
                raise ValueError("No eligible, bound validation selection")
            evidence_path = ROOT / selection["validation_report_path"]
            if sha(evidence_path) != selection["validation_report_sha256"]:
                raise ValueError("Committed validation evidence changed")
            evidence = json.loads(evidence_path.read_text())
            winner = choose_window(evidence["candidates"])
            if (evidence["holdout_evaluated"] is not False or winner is None
                    or winner["months"] != selection["months"]
                    or evidence["mlflow_run_id"] != selection["validation_run_id"]
                    or evidence["source"]["commit"] != selection["validation_source_commit"]):
                raise ValueError("Selection is not supported by validation-only evidence")
            months = selection["months"]
            if months not in plan["window_months"] or selection["label"] != (str(months) if months else "expanding"):
                raise ValueError("Selected window is outside the prespecified grid")
            config, bk, X, y, masks, identity, lock, outcomes = get_data(plan)
            end = pd.Timestamp(plan["final_train_end"])
            start = max(config["window_start"], end - pd.DateOffset(months=months)) if months else config["window_start"]
            train = bk.arrival.ge(start) & bk.arrival.lt(end)
            if (train & masks["test"]).any() or not outcomes.loc[train, "status_date"].lt(plan["final_fit_as_of"]).all():
                raise ValueError("Training overlaps holdout or has unmatured labels")
            counts = bk.loc[train, "hotel"].astype(str).value_counts()
            if any(counts.get(hotel, 0) < plan["minimum_training_rows_per_hotel"] for hotel in config["hotels"]):
                raise ValueError("Insufficient final training rows")
            log_common(mlflow, plan, identity, state)
            mlflow.log_artifact(str(selection_path), "protocol")
            mlflow.log_params({"selected_months": selection["label"], "train_start": str(start.date()),
                               "train_end": plan["final_train_end"], "train_rows": int(train.sum())})
            model = fit(list(X.columns), train, X, y, seed=config["seed"])
            p = model.predict_proba(X.loc[masks["test"]])[:, 1]
            report["holdout_evaluated"] = True
            frame = pd.DataFrame({"hotel": bk.loc[masks["test"], "hotel"].astype(str),
                                  "y": y.loc[masks["test"]], "p": p})
            hotels, tables = score_frame(frame, lock["thresholds"])
            report.update(status="PASS" if all(v["gate"] == "PASS" for v in hotels.values()) else "FAIL",
                          source=state, selection=selection, plan_sha256=sha(PLAN_PATH), identity=identity,
                          identity_verified=True, thresholds=lock["thresholds"], hotels=hotels,
                          train_start=str(start.date()), train_end=plan["final_train_end"], train_rows=int(train.sum()),
                          latest_training_status=str(outcomes.loc[train, "status_date"].max()),
                          selected_on_holdout=False, historical_holdout_already_exposed=True)
            save_model(model, output / "booking_model.joblib", top_agents=select_top_agents(bk, masks["train"]),
                       feature_columns=list(X.columns))
            report["candidate_artifact_sha256"] = sha(output / "booking_model.joblib")
            pd.DataFrame([{"hotel": hotel, **row} for hotel, rows in tables.items() for row in rows]).to_csv(
                output / "reliability.csv", index=False)
            plot_reliability(tables, output)
            mlflow.log_artifact(str(output / "booking_model.joblib"), "candidate")
            for hotel, score in hotels.items():
                mlflow.log_metrics({hotel.replace(" ", "_") + "." + k: float(v)
                                    for k, v in score.items() if isinstance(v, (int, float))})
        except Exception as error:
            report.update(status="ERROR", error_type=type(error).__name__, error=str(error))
        (output / "report.json").write_text(json.dumps(report, indent=2, allow_nan=False) + "\n")
        mlflow.log_artifact(str(output / "report.json"), "evaluation")
        mlflow.set_tag("gate_status", report["status"])
    return (0 if report["status"] == "PASS" else 1), report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("validate", "final"))
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--selection", type=Path, default=ROOT / "config/rolling-window-selection.json")
    args = parser.parse_args()
    code, report = validate(args.output) if args.mode == "validate" else final(args.output, args.selection)
    print(json.dumps({k: report.get(k) for k in ("status", "mlflow_run_id", "holdout_evaluated", "selection", "error")}, indent=2))
    for candidate in report.get("candidates", []):
        print(json.dumps({"window": candidate["label"], "margin": candidate["minimum_margin"],
                          "hotels": candidate["hotels"]}, indent=2))
    if report.get("hotels"):
        print(json.dumps(report["hotels"], indent=2))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
