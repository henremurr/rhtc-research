# Government Policy & Strategic Influence — federal lobbying
News Feed → News Source Manager → Government Policy & Strategic Influence — Lobbying Disclosures.

Official LDA API: https://lda.gov/api/v1/filings/ (LD-1/LD-2 records; no LD-203 donor records).
Optional Railway variable LDA_API_KEY uses token authentication; anonymous access is supported.
The OpenSecrets link is supplementary research only; the retired public API is not called.

Default daily scan 05:30 Pacific; 20 requests per UTC day, adjustable from 1–30. Manual runs and API tests share the persisted cap; an HTTP 429 stops a scan and blocks claims for one hour. Each page is limited to 25 records; a rolling two-day lookback with overlap is sorted newest first. High-volume dates can exceed the cap, so coverage is not exhaustive; the reported count and bounded status are visible. No automatic AI calls or paid search. No provider response bodies, individual donor lists, personal addresses or individual lobbyist fields are stored. Specific issue descriptions are filing excerpts rather than verified facts.

Only issue descriptions with concrete Three Peaks subject terms qualify. Cross-peak filings are labeled Cross-Peak. Watchlist relevance uses the existing conservative local name matcher. Primary keys are official filing UUIDs; changed evidence updates the same article, distinct amendments are retained and must not be added together as new expenditures. Reported lobbying expenses and consultant income are separate values; not amounts per issue. Filing posting date is separate from the filing reporting period. Permanent news deletions, topic and relevance overrides are respected. Existing generic paid search and semantic dedup do not process this official source.

The source row records requests, failures, latency, relevance and duplicate statistics. The dashboard reports $0 provider fees; infrastructure costs may still apply. Disable lda.gov in the source list to stop both manual and scheduled runs. Turn off the automatic schedule for manual access only.

OpenSecrets licensing, OpenFEC individual contributions and additional spending integrations are deliberately outside this first phase. GovInfo already covers legislation and regulatory documents. Live provider acceptance remains subject to a production connection test.
