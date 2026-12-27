# Phase 4 — Cross-Source Intelligence

News Feed → News Source Manager → Cross-Source Intelligence — Government & Corporate Evidence.

Read-only, on-demand local evidence from GovInfo, Federal LDA, USAspending and SEC EDGAR.
Default 90-day publication/action/filing window (7, 30, 90, 180, 365 days), current Three Peaks
universe or holdings-only, with peak and ticker selection. Each provider's existing retrieval,
schedule, budgets and controls are unchanged; no new API or AI fees. A consistent SQLite
read snapshot is used. The matrix shows direct evidence counts, not a risk or confidence score.

**Attribution:** GovInfo title/excerpt requires a unique multiword normalized issuer name or
qualified ticker. LDA requires the unique normalized issuer/client name; award-only aliases are
not treated as lobbying aliases. USAspending rechecks the verified current recipient mapping and
excludes uncertain or conflicting action identities. Signed contract and grant action obligations
are separate; loans are not summed. EDGAR uses the issuer ticker and filing metadata. Metadata
does not establish what a filing says. Historical news permanently deleted by the user is excluded.

**Relationships:** When a ticker is selected, the view compares explicitly cited Congress/bill
identifiers (e.g. BILLS-119hr10 or H.R. 10 (119th Congress)) or public-law identifiers against
stored corresponding GovInfo packages. Unqualified bill numbers are not linked. No inferred
bill-to-law crosswalk, no fuzzy title/keyword correlation and no claimed causal relationships.
References can come from LDA issue text, award action description or previously cached official
SEC text; no model-generated brief is used as primary evidence. The latest 30 available cached SEC
texts in the window are inspected up to 200,000 characters each; checked/truncated counts are shown.
A match is an explicit citation, not an assessment of how the cited measure relates to the company.
Related-sector policy items are separate context, not direct company attribution.

Evidence coverage is bounded to newest 5,000 records per source in the selected window. Source
availability, last non-test scan status, disabled sources and truncation are visible. The company
timeline displays up to 60 attributed records; shared policy citations up to 20 groups, 8 citing
records and 5 official publications per group, with counts. Context displays up to ten recent
policy publications. No evidence in the stored sample does not imply absence. No automatic trade
actions, predictive scores, spending totals across providers, lobbying causation, or funding claims.

No new tables or migrations, no scheduled jobs, no writes by the cross-source endpoint.
