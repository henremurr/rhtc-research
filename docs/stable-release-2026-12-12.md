# RHTC stable baseline v2026.12.12

Approved December 12, 2026. The source reference is [`stable/v2026.12.12`](https://github.com/henremurr/rhtc-research/tree/stable/v2026.12.12). It includes the weekly-review fixes in [PR #602](https://github.com/henremurr/rhtc-research/pull/602). The prior [`stable/v2026.11.22`](https://github.com/henremurr/rhtc-research/tree/stable/v2026.11.22) and [`stable/v2026.11.15`](https://github.com/henremurr/rhtc-research/tree/stable/v2026.11.15) branches identify earlier releases.

## Application behavior

- **Options reporting.** The Trade Sheet and Income Timeline share selected-call expiration and gross-assignment calculations. Premiums are aggregated in cents. The timeline lists current covered-share value by account. The Trade Sheet calculates cost from the matched account's recorded share price or the current price for an unheld stock. Assigned equals gross proceeds less cost. Maximum adds premium income.
- **Screener and PDFs.** The dashboard supports multiple account and peak selections, multiple accounts on weekly income reports, and a covered-call picker that can rank by gross bid per contract. The Trade Sheet PDF sizes its columns to fit their contents. The report preview supports sign-in and retry after a session expires.
- **Forward Intelligence Score.** The API verifies complete factors, approval, review rationale, and the 12-hour evidence window. The browser applies only the approved bounded adjustment while the assessment remains fresh.
- **Infrastructure Audit.** The inventory reports the approved baseline version and date alongside the running Railway Git commit. The watchlist, news, reports, and prediction data are persisted independently of Git on the configured Railway volume.

## Verification and recovery

The regression workflow covers reporting calculations, authenticated HTTP routes and PDF recovery, Open Tax Lot safeguards, news fact checks and topic persistence, prediction and calendar behavior, and an isolated SQLite backup of Long Game reports and checkpoints. The production smoke workflow verifies service health, the sign-in page, and access control for protected dashboard routes.

The [weekly-review evidence](weekly-review-2026-12-11.md) records open checks, including hands-on signed-in production validation, iPad Safari PDF behavior, and a restore drill against a production backup in an isolated environment. Railway records verified daily volume backups and a recent prediction database maintenance run. A Git source baseline does not contain application data. If recovery requires data restoration, verify the backup by restoring it into an isolated environment and checking database integrity and representative records before changing production.
