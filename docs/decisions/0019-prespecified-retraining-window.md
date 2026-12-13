# ADR 0019 - One prespecified expanding-window retraining experiment

Date: 13 December 2026. Status: plan recorded before fitting this candidate.

## Problem and authorization

Entry 2 requires both a failing and a passing CI example. The reference learner
fails Resort's original calibration gate. A passing expected-failure reproduction
check is not a passing model gate. Luke requested the permitted retraining-window
route on 13 December 2026. This is a separate candidate, not an alteration of the
original reference result or a substitute calibration extension.

## Decision before fitting

Use exactly one candidate, defined in `config/retraining-plan.json`. Keep the
supplied LightGBM parameters, seed, booking features, both hotels and every
threshold in `config/evaluation-lock.json`. Extend training from July 2015 through
August 2016, adding the second summer peak. This calendar rationale addresses
seasonal representation without searching over windows for a green 2017 result.
Do not shorten training to a favourable subset or change hyperparameters.

September is a label-maturity gap: fit as of 1 October, with every training
outcome strictly earlier than that date. Validate on October-November 2016;
December is a second maturity gap, with every validation outcome strictly before
1 January 2017. Fail on any unmatured label rather than drop rows according to
an outcome-dependent rule. No validation or holdout row enters fitting.

Freeze the original pre-July-2016 agent vocabulary, feature columns and full
2017 holdout fingerprint. This is a restricted retraining experiment with an
unchanged representation, not a simultaneous vocabulary experiment. Verify the
existing entire identity lock before any fitting. Check both hotels against the
unchanged AUPRC, expected/observed and ECE thresholds on validation. Only if both
pass, predict and assess the same January-August 2017 holdout.

If validation fails, do not score this candidate on the holdout. If the holdout
fails, preserve that result and stop; no second window or threshold search is
allowed in this experiment. A passing result means retrospective eligibility
under these engineering checks, not permission to move champion aliases or
operate an overbooking policy.

## Alternatives rejected

- Relaxing ratio/ECE limits: no independent business-cost justification.
- Dropping Resort or pooling its failure away: both hotels remain in scope.
- Using the supplementary calibrator: changes the evaluated pipeline instead
  of exercising Entry 2's permitted learner retraining-window option.
- Random retraining or choosing among windows using 2017 scores: contaminates
  evaluation and cannot justify a passing example.
- Training through December 2016: leaves no independent pre-holdout validation
  window or maturity gap for this design.
- Training only on 2016: discards historical coverage without a separately
  established reason for forgetting it.

## CI and release boundary

Retain the original failing gate. The candidate must have its own clearly named
CI evidence with real per-hotel quality checks; never convert expected failure
to success. Do not publish the unchanged serving model because a different
offline candidate passes. Version the plan before execution, record source,
plan and data hashes and MLflow lineage, and preserve the evaluated artifact.
Do not claim a green GitHub run until its jobs complete.

## Limits

The historical holdout and its failure have already been exposed. This plan is
recorded before this candidate's fitting/scoring, but is not an untouched
prospective study or independent human review. Validation spans only two months;
seasonal generalisation and operational booking-time availability remain limited.
Outcome maturity uses recorded final status dates, not audited event-write logs.
