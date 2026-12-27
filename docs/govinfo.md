# GovInfo government and regulatory intelligence

Open News Feed → News Source Manager → Government & Regulatory Intelligence — GovInfo.
Uses the Railway service variable GOVINFO_API_KEY, sent only via an HTTPS header to api.govinfo.gov.
No key is returned to the browser. No additional paid AI or search service is used for ingestion.

Eight selectable categories: Federal Register, congressional bills, public laws, committee reports,
hearings, presidential documents, federal budget, Unified Agenda (a targeted Federal Register query).
The search service sorts by last modified; initial 90-day and rolling seven-day update windows.
One bounded page per category (up to 500 results, at most 4,000 across all eight); title/available excerpt must match Three Peaks terms.
Metadata and an official HTML excerpt are retrieved selectively for new records within the cap.
The first completed scan at the higher limit revisits the 90-day window once. Scan history shows the actual retrieved count, provider-reported total when available, and relevance, duplicate and newly stored counts per collection. No guaranteed exhaustive coverage. Date issued remains separate from modification and retrieval dates.

Defaults: automatic daily 05:00 America/Los_Angeles, 30 requests maximum per UTC calendar day
(shared with manual scans and the connection test), including unsuccessful calls. Scan claims and
request counts are persisted. The separately confirmed Run now — override daily limit action
bypasses only the application's daily limit for one manual scan (maximum 30 requests per run).
All requests still count toward today's total, and the saved schedule and normal daily allowance
are unchanged. The override cannot run while another scan is active or the source is disabled.
A provider HTTP 429 stops the run immediately; no provider limit is overridden. Manual scan and API test are independent of the paid news scanner.
Disable GovInfo in the source manager to stop all retrieval; disable automatic schedule to allow manual only.
The cost ledger and Application Metrics report GovInfo at an estimated zero provider fee.

Documents use stable package/granule URLs and last-modified revision checks. No duplicate AI processing.
News filters/heat maps and Ask Three Peaks use existing stored evidence. Watchlist matches use the
existing local matcher. The dashboard shows primary-source publications and explicitly extracted regulatory
dates as catalysts. Holdings-specific review prompts and tracker drafts require explicit ticker matches;
they are not trade orders or recommendations. Tracker changes require the existing user confirmation.
No automatic equity-investment classification or assumption of an awarded or funded contract.
Bill versions are distinct, and an enrolled bill does not prove enactment; an official public law does.
Government dates extracted from metadata or explicit notice text should be checked against original documents.
Existing user topic overrides and permanent news deletions are retained.

### Manual document research

Use View Full Text, Save Full Text or Analyze Document on a GovInfo news item or in the News Source Manager. Retrieval uses the official package or granule HTML endpoint and is counted against the normal GovInfo request limit; an explicit one-request override is available. Text viewing uses a bounded 30-minute in-memory cache; Save retains the current document revision in SQLite. Text over 4 MiB or unavailable HTML is not silently truncated: open the official record. Analysis is user-triggered only, uses the configured OpenAI analysis model with no web tools or automatic retries, and is subject to API Cost Management. It reuses a stored briefing for the same revision, reports estimated usage cost, and labels analysis of documents above 40,000 characters as excerpt-based. No new paid AI is used by scans, viewing, or saving.

### Phase 3 — Legislative Intelligence

Open News Feed → News Source Manager → Legislative Intelligence — Bills, Laws & Regulation.
It reuses existing GovInfo retrieval, schedule, API key and request cap. No new API or AI fees
are incurred by the tracker or its Follow measure action. Existing optional document analysis
retains its separate user-triggered cost controls.

The tracker groups stored congressional bill versions by Congress, bill type and bill number
using the official GovInfo package identifier (see https://www.govinfo.gov/help/bills).
Public laws use their own Congress/law number identity; rules, reports, hearings, executive and
budget documents remain individual publications. A bill and a law are not linked by title or
similarity. The Congress.gov link is for independently verifying current bill status, actions and
relationships. The tracker reports latest stored publication dates and stages, including same-day
versions with no established order; it does not assert the present legal status, legislative
probability, obligations, awards or causation. Public law identification requires the official
public-law package format (https://www.govinfo.gov/help/plaw).

Search/filters: measure identifier/title, publication window, Three Peaks (including Cross-Peak),
document type, latest stored stage, policy topic (local keyword tags), watchlist mention and followed measures.
Following is persistent and sorts priority measures first; it does not trigger new external
requests or change the GovInfo ingestion scope. All stored matching measure versions in the last
5,000 documents are shown, even if some versions are outside the selected publication window.
Pages contain 30 measure groups. The coverage limit is indicated in the UI. Ticker mentions use
existing local matching and do not identify beneficiaries. Official document links, dates and
existing analysis controls remain available; permanent news deletions are excluded. GovInfo's
existing subject search also includes additional strategic-industry terms. There is no automatic
appropriation-to-obligation match or inferred beneficiary; cross-source correlation belongs to
Phase 4.
