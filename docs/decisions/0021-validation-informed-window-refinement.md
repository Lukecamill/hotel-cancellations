# ADR 0021 - Exploratory refinement on development data

Date: 13 December 2026. Status: refinement recorded before its fits.

The complete grid in ADR 0020 produced no eligible window. Its stop rule was
observed: no final fit or holdout prediction occurred. Its full aggregate report
is retained as stage1-report.json, with MLflow run 35d411f5438d4c3caeefe1600b22eb26.

The three-month window passed Resort calibration (ratio 0.879929) but narrowly
missed AUPRC (0.548958 versus 0.55). Six months passed Resort AUPRC (0.595199)
but missed its ratio (0.838495 versus 0.85). This is development evidence for a
recency/sample-size trade-off, not grounds to round a failure into a pass.

The previous fixed-grid stop decision is explicitly revised to allow ONE
exploratory refinement: four and five months, exactly the intervening whole
months. Preserve all earlier failures. This extension is based on validation
results and must not be presented as a choice made before seeing validation.
No candidate holdout predictions have occurred. Model/feature recipe and every
threshold remain unchanged. The new protocol is in window-refinement-plan.json.

Use the same 2016 folds, maturity safeguards, per-hotel checks and selection
rule. If neither candidate passes validation, stop without final fitting. If one
or both pass, record and commit the selected window before a single final
2017 assessment. No further grid extension or post-holdout tuning is permitted
in this study. CI may reproduce a locked decision but must not choose another
window to repair an unsuccessful 2017 result.

This is ordinary exploratory development on repeatedly used validation data,
not an independent validation study. The original 2017 holdout was already
exposed for the baseline, so a selected-candidate result remains retrospective.
Passing thresholds would establish only these engineering criteria. The module
assesses reasoning and evidence, not an assurance of a particular grade.
