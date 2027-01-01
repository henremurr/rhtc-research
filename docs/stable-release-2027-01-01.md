# RHTC stable release v2027.01.01

January 1, 2027 · [Stable source](https://github.com/henremurr/rhtc-research/tree/stable/v2027.01.01) · [Previous baseline](stable-release-2026-12-12.md) · [User guide](../USER_GUIDE.md)

This baseline includes application changes through `ad54929`, the release metadata and the updated references. Infrastructure Audit reports v2027.01.01 and the running Railway commit separately.

## Changes since December 12

- The Intelligence Briefing combines account-scoped heat maps, review priority, three feedback choices, quarterly data and saved evidence. The investment summary uses rules and the selected chart range. Its confidence labels are qualitative. The chart selector measures price return to the latest observation, excluding dividends, fees and option premiums.
- Watchlist Manager supports 3,000 ticker/account pairs and compact tablet totals. Saved filters, earnings views, covered-call comparisons, roll scenarios, Level sizing and portfolio rebalancing support position review. Simulated quantities do not establish option coverage.
- Brokerage reporting adds reusable CSV formats, Fidelity duplicate review, cash notes, holdings and Trade Sheet reporting changes, and [tax expense tracking](tax-expenses.md).
- [News](news-topic-ingestion.md) adds attachment ingestion, manual classification, industry and ticker selection, bulk unmatched-story review and fact-check recovery. SEC filings and public records support [cross-source research](cross-source-intelligence.md) and [experimental warnings](strategic-signals.md).
- The [scheduler](prediction-schedule.md) separates provider discovery from research. Market cards show probabilities and portfolio context. The [calendar](strategic-catalyst-calendar.md) supports dated notes and individual dismissals.

## Release checks and recovery

Run the Python and Node suites described in the [README](../README.md), generate the guide, and verify the two reference PDFs. Verify that the stable branch and release commit match. After deployment check Railway status, public health, login availability and the authentication boundary on dashboard review. For signed-in acceptance, check the version in Infrastructure Audit, compare a known holding with its chart cost line, open the guide and review scan timestamps. Use test data for destructive workflows.

The source branch excludes live records, credentials and provider settings. Preserve the entire persistent volume including database sidecars and attachments. For rollback, redeploy the prior known-good Railway build after checking schema compatibility. Validate a backup in isolation before restoring any live data. A code rollback alone cannot undo saved edits, deletions or migrations.

Local release verification on January 1 passed 583 Python tests with 78 subtests and six warnings, plus 39 Node tests. The user guide was regenerated and all three PDF opening pages were rendered for inspection. Local documentation links resolved. These checks did not include a production data restore or a signed-in iPad session.
