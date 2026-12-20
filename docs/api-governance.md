# RHTC API cost governance

## December 2026 baseline and audit

The owner supplied $180.27 OpenAI spend for December 1–20 ($9.0135/day, recent peak about $30). Web tools were $113.20, GPT-4.1-mini $40.17, GPT-5-mini $14.18, GPT-5.4-mini $12.22 and speech $0.51. The components sum to $180.28, a one-cent discrepancy. At $0.01 per search the implied count is 11,320. An 80% cut alone would leave about $4.49/day if other costs were unchanged. Reaching $2 requires about 78% savings overall. These are scenarios. No invoice, historical token series or daily request export was available for verification.

Railway caring-gentleness production, last 500 service log rows per UTC day sampled December 12, 13 and 19. The December 19 sample included 339 News Fact Check and 21 News Topic Suggestions GPT-5-mini HTTP 404 fallback messages. A rejection does not prove spend. The retry may invoke paid research. The scan loop introduced December 5 (#485) drained all unchecked stories four at a time after each scan, requiring web search and allowing six calls per story. December 13-era research UI and fallback changes exposed more paths to complete requests. Samples are biased by activity and retention. No causal attribution to December 13 is established.

| Integration | Callers and controls |
|---|---|
| OpenAI /v1/responses with web_search | options/api.py Buffett and CEO (8), stock (6), ticker news (5), quick ticker (6), news.py fact check and impact (6), funded_backlog.py SEC (4). Numbers are maximum tools per response. |
| OpenAI Responses without web tools | Topic suggestions, translation, news and report summaries, podcasts, Ask Three Peaks, Long Game, Structural Uncertainty and prediction semantic batches. Model defaults and environment overrides in model_fallbacks.py and callers. Preserve structured output, citations and reasoning budgets. |
| OpenAI /v1/audio/speech | Podcast audio, gpt-4o-mini-tts. Unpriced speech uses provisional allowance unless a request rate is configured. |
| Perplexity /search and /v1/sonar | News scans, calendar reactions, infrastructure checks, company descriptions and Three Peaks batch. Standard/fast search and sonar/sonar-pro fallback. |
| Finnhub and Tradier | Profiles, financials, earnings, quotes, expirations and chains. Count requests without assuming marginal subscription cost. |
| Background | News Pacific schedule with daily scan cap and atomic slot claim. Prediction research every 900 seconds retains independent request/token limits, candidate reuse and lock. Calendar hourly refresh, Kalshi, catalog, maintenance and health jobs retain existing schedules. |

## Operations

Single Railway service, shared persistent RHTC_DATA_DIR required. The application HTTPX async observer reserves before SDK transport. Synchronous public market probes use existing metrics only. A second independent volume would break shared enforcement. Provider proxies on custom hosts need explicit mapping. Existing Application Metrics is an aggregate view with partial token cost. Use API Cost Management for search-inclusive spend. Do not add the two totals.

api_costs.sqlite3 uses BEGIN IMMEDIATE for policy, reservations and settlement. UTC periods use admission date. Estimate input from request bytes and reserve requested output and maximum web tools. USD rates per million input/cached/output are 0.25/0.025/2 for GPT-5-mini, 0.4/0.1/1.6 for GPT-4.1-mini and 0.75/0.075/4.5 for GPT-5.4-mini. Verify against contract and adjust RHTC_METRICS_RATES_JSON (full replacement). Unknown usage, search context, audio, in-flight work and price changes can produce billing differences. A 4xx releases the reservation. Transport and server uncertainty retains it. Stale pending entries become uncertain after 15 minutes at the next AI admission. Ledger errors block AI and leave market reads available.

Only request hashes and numeric metadata enter monitoring. A separate research table holds short-lived JSON results for selected public research, keyed by provider URL, authorization scope and canonical request digest. Expired records are purged at AI admission. Changing TTL clears the cache. Prompt prefix caching is provider-managed. No new external batch uploads. Existing prediction batches and grouped news searches continue. Changed headlines or excerpts archive prior evidence in news_check_history before rechecking. Matching is conservative and can flag editorial changes. Repeated unavailable models cool down for 15 minutes per process and workflow. Time-sensitive portfolio analyses bypass response reuse.

## Seven full UTC days after deployment

Use the most recent RHTC_COST_WINDOW aggregate in Railway logs, never sum overlapping snapshots. Check uptime and missing days. Reconcile closed OpenAI billing days in the dashboard and compare seven days with $63.0945 and about 3,962 implied searches (80% reduction goal about 792). Compare retries, requests, cached/input/output/reasoning tokens with prior Application Metrics where available. Count deferrals, unpriced costs, stale articles and pending checks. Review holdings, watchlist, AI/I, EFM/I, DS/I and cross-peak samples against dated primary evidence, recording factual errors, missing catalysts, source lag, classification and citation quality. Record unmatched coverage and uncertainty before recommending changes. Never substitute estimates for measured savings.

## Rollback

If health, sign-in or stored research fails, redeploy the prior known-good Railway revision eed701f (deployment d5150ee2-47b8-4d71-bc75-b0dabb5bb382) or revert the merged change through GitHub CI. Retain the volume, policy, archived checks and ledger. Verify /health, login, unauthenticated API rejection, stored reports and portfolio. Earlier code ignores additive tables and removes the new guard, so monitor billing immediately. Locally verified prior code opens a newly migrated synthetic database, reads a saved news row and returns HTTP 200 on /health. No production rollback was performed.
