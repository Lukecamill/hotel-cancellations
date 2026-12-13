# ADR 0020 - Predefined rolling-window selection on pre-2017 data only

Date: 13 December 2026. Status: plan committed before fitting these windows.

## Why a new experiment

The single second-summer candidate in ADR 0019 failed validation and was stopped
without scoring the holdout. Its local and GitHub results remain immutable
historical evidence. Luke requested further compliant work toward the CI
requirement. This separately versioned design investigates a different question:
whether a fixed recency policy can handle the already documented channel/segment
drift better than retaining all historical training data. It does not erase the
prior rejection or change its stop rule retrospectively.

## Choices fixed before evaluation

Use exactly the quarterly retention horizons 3, 6, 9 and 12 months and an
expanding-history comparator. These span the responsiveness/sample-size/seasonal
coverage trade-off. Pool training across both hotels. Retain the supplied
LightGBM implementation, all parameters and seed; no weights, new inputs,
calibration transform or feature selection. Reject any training cohort with
fewer than 1,000 rows for either hotel.

For each horizon, evaluate on two disjoint pre-2017 folds: July-August and
October-November 2016. Training ends one month before each fold starts; all
training statuses must be recorded before fitting. Validation labels must mature
before their recorded as-of boundary. Do not remove individual rows to repair
maturity. Fold-specific agent vocabularies use fold training rows only; the final
refit uses the original June-2016 vocabulary to preserve the complete frozen
2017 feature/label identity. No training mask includes a validation or test row.

Pool only the out-of-time validation predictions for each horizon and apply the
original per-hotel AUPRC, ratio and ECE checks. Publish every horizon and every
fold, including failures. Pooling measures quality across the two seasons; it
does not imply each month or fold passes. Among eligible horizons, select the
largest minimum signed distance to the metric boundaries across both hotels;
resolve exact ties in favour of longer history. The comparison and tie-break
are defined in `config/rolling-window-plan.json` before fitting.

If no horizon passes validation, stop with no final fit or holdout prediction.
Otherwise record and commit the validation selection before the final fit.
Refit that horizon on arrivals before December 2016, with a December maturity
gap and labels recorded before January 2017. Assess the frozen January-August
2017 cohort once. A failure remains a failure; do not extend the grid or change
thresholds. A matching CI refit is reproduction of the same experiment.

## Controls and limits

The original reference learner and failed Resort gate remain available and
required by reproduction checks. Main's strict gate/merge policy and release
controls remain intact during the experiment. No aliases, deployed models or
policy quantities are changed by an experiment result. Only code, plan and
aggregate diagnostics are published under the user's existing authorization.

All 2017 outcomes have previously been exposed in the coursework, so this is
retrospective evidence and cannot be described as a pristine prospective test.
The two pre-2017 folds are development data; trying several windows introduces
selection optimism even without test-based selection. The final gate and
per-fold diagnostics must be reported honestly. This work addresses the brief;
it does not guarantee a mark or operational approval.
