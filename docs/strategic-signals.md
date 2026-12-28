# Phase 5 — Predictive Strategic Intelligence (experimental)

News Feed → News Source Manager → Predictive Strategic Intelligence — Early Warnings & Validation.
The local 30-day Phase 4 evidence window supplies directly attributed company records. Filters:
Three Peaks, holdings/master universe, review indicators, follow-up hypothesis and deobligations.
Recent direct policy/lobbying attention (7 days), positive or negative signed federal award
actions (30 days), recent SEC filing metadata (7 days), and uncertain/conflicted award identities
are separate review indicators. Supporting evidence links are provided. Contracts and grants
remain separate signed obligations; loan actions are excluded from signed amounts. No automatic
trade, return forecast, causal finding, security rating or calibrated probability.

Research hypothesis v1: at least one positive, verified contract/grant action plus at least one
directly attributed GovInfo or LDA record in the trailing 30 days. Compare against the simple
prior-positive-action-only persistence baseline and observed base rate. This is explicitly an
unvalidated experimental binary flag, not a stock signal, and does not imply that a particular
policy or lobbying activity resulted in an award.

Prospective validation:
- Capture contemporaneous immutable, versioned cohorts at least 30 days apart, for current Three
  Peaks tickers with unique award mappings, independent of display filters. Capture requires
  stored unbounded feature-source samples and a completed/partial/bounded recorded scan for
  GovInfo, lobbying and USAspending. Sample limitations remain in capture metadata.
- No reconstructed historical predictions. First cohort begins only when prerequisites are met.
- Outcome: a positive signed verified contract/grant action dated within the 30 days after capture,
  observed in the local evidence store when evaluated. This is not actual exhaustive federal
  award incidence, cash receipt, or company revenue.
- Wait at least 14 additional days for reporting lag; require a documented full, unbounded
  non-test USAspending scan started after that lag, whose lookback covers the outcome window,
  with captured per-ticker recipient fingerprints matching both scan and current mappings.
  Partial scans are not treated as negative outcomes. Uncertain, conflicting, deleted and
  changed-mapping ticker outcomes are censored. No qualifying scan after another 30 days
  produces a not-evaluable cohort. Completed evaluations are frozen.
- Display evaluated/excluded counts, observed base rate, confusion matrices, precision and
  recall for both hypothesis and persistence baseline, null when undefined. No aggregate
  calibration or probability is claimed; small samples and sampling/reporting bias remain.
- Capture stores ticker, binary flags and mapping hashes, not raw documents or account values;
  evaluation stores aggregate outcomes only. Permanent deletions remain excluded from current
  evidence and censor affected outcomes before evaluation. Historical aggregate results are frozen.

Daily maintenance is local at or after 06:30 Pacific; manual capture/evaluate button obeys
the same cohort spacing and evaluation requirements. No additional API requests or paid AI.
The existing USAspending scheduler adds recipient-mapping fingerprints to its scan result
for prospective coverage auditing, with no new requests. A single new SQLite cohort table is
created idempotently. No backfill, historical performance claims, or modifications to trading
and prediction-market execution. 
