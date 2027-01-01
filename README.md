# RHTC Three Peaks Research Platform

A Railway-ready FastAPI service that:

- analyzes batches of article URLs with Perplexity Sonar;
- classifies results into AI/I, EFM/I, DS/I, Cross-Peak, or Other;
- maps stories to configured portfolio symbols;
- assigns bullish/bearish assessments and materiality tiers;
- optionally generates a branded PDF report.
- serves an options screening dashboard at `/options` with an RHTC research watchlist, Tradier quotes when configured, and clearly marked illustrative preview data otherwise.

## Stable baseline

The January 1, 2027 baseline is [`stable/v2027.01.01`](https://github.com/henremurr/rhtc-research/tree/stable/v2027.01.01). See the [User Guide](USER_GUIDE.md), [technical release record](docs/stable-release-2027-01-01.md), and [historical weekly review evidence](docs/weekly-review-2026-12-11.md).

The [previous stable release](docs/stable-release-2026-12-12.md) remains available. Infrastructure Audit shows the baseline and the running commit separately. A stable branch captures code and documentation only. Back up persistent data independently.

### Documentation directory

- **Research** — [News sources](docs/news-source-manager.md), [topic classification](docs/news-topic-ingestion.md), [GovInfo](docs/govinfo.md), [lobbying](docs/lobbying-intelligence.md), [USAspending](docs/usaspending-intelligence.md), [cross-source evidence](docs/cross-source-intelligence.md) and [experimental strategic signals](docs/strategic-signals.md).
- **Monitoring** — [prediction scheduler](docs/prediction-schedule.md), [catalyst calendar](docs/strategic-catalyst-calendar.md) and [economic outcomes](docs/strategic-calendar-economic-outcomes.md).
- **Operations** — [application metrics](docs/application-metrics.md), [API governance](docs/api-governance.md), [cost CSV](docs/api-cost-csv.md), [tax expenses](docs/tax-expenses.md), [data model](assets/RHTC_Application_Data_Model.pdf) and [operating calendar](assets/RHTC_Application_Use_Calendar.pdf).

Run `python scripts/build_user_guide_pdf.py` to generate the printable guide from the same Markdown used by the dashboard preview. Validate with `python -m pytest -q tests` and `node --test tests/*.cjs`.

## Options dashboard

Run `uvicorn main:app --reload` and open `http://127.0.0.1:8000/options/`.

The [Strategic Catalyst Calendar](docs/strategic-catalyst-calendar.md) in Dashboard Review combines official event schedules, verified economic outcomes, and market evidence for the selected account.

In **Decisions and Triggers**, open **Compare trades and outcomes** under a saved covered call. **Weekly income** ranks screened rolls by the one-time net credit divided by weeks until replacement expiry. Set a minimum weekly credit to require a higher threshold. **Reduce downside** compares closing the call and selling the covered shares. The comparison also includes keeping the current call, buying it back while keeping the shares, and estimated changes in value for a 20% stock move. The estimates use Tradier bid and ask quotes before fees and taxes. Use the brokerage account to verify the position and place any trade.

The dashboard is protected by a shared password. Set `RHTC_DASHBOARD_PASSWORD` in the server environment to a unique passphrase of at least 20 characters before signing in. Railway: add it under the service's Variables; do not commit or reuse an account password. If the variable is missing or too short, dashboard pages and APIs fail closed. The seven-day session cookie is HttpOnly, SameSite=Strict, and signed with the password; changing the password invalidates existing sessions. The dashboard and its data, including on-demand OpenAI symbol analysis, require sign-in. Use **Log out** to end a session.

The dashboard loads the shared RHTC symbol list from `/options/api/watchlist`. The list is stored in SQLite under `RHTC_DATA_DIR`; the Railway service must mount a persistent Volume at `/data` and set `RHTC_DATA_DIR=/data` to retain edits across deployments. Set `RHTC_WATCHLIST_ADMIN_TOKEN` to a private secret to authorize edits. The management UI prompts for this token when a change is saved. Do not commit the token. The first-time browser import can migrate the previous browser-local list into shared storage.

The initial research universe contains 129 symbols, including XTND and OPTX in DS/I. The watchlist is a research universe, not a verified brokerage holdings ledger. Future RHTC analysis should use the live `/options/api/watchlist` endpoint as the current symbol source.

The **RHTC News** tab searches current web results across AI compute, energy and infrastructure, defense and security, space, and selected think-tank research. It stores deduplicated source links and excerpts in the same persistent SQLite database. A daily scan starts at 6:00 a.m. Pacific; **Scan for news** runs an on-demand search. Searches use Perplexity Search API Fast Search with five topic queries in one request. No generative summary call is made. The feed requires the server-side `PERPLEXITY_API_KEY` already used by `/batch-analyze`; keep it in Railway Variables. Stored items are retained for 90 days, while the dashboard shows the most recent 14 days. Five-query searches are billed as one successful request under Perplexity's Search API pricing.

The first screen loads 25 illustrative symbols without a Tradier token. With a sandbox token, scans are capped at 10 symbols per request to reduce the chance of exceeding Tradier's 60 market-data requests per minute; use ticker search or Peak filters to narrow the scan. Focus symbols are a curated research subset, not a verified position ledger.

Set `TRADIER_API_TOKEN` in the server environment to request Tradier market data. Set `OPENAI_API_KEY` to enable the short dashboard research note and the on-demand, cited ChatGPT analysis opened from the AI icon next to a ticker. The analysis uses current web search; without the key, the short note uses deterministic text and the symbol analysis is unavailable. `OPENAI_MODEL` optionally overrides the default model, and `OPENAI_ANALYSIS_MODEL` can override the symbol-analysis model. Keep both keys server-side; never commit tokens. No quote or trade action is submitted to a broker.

For an individual Tradier account, find the sandbox token under [Tradier API Settings](https://web.tradier.com/user/api). The dashboard defaults to `https://sandbox.tradier.com/v1`; sandbox market data is delayed about 15 minutes. Configure `TRADIER_API_TOKEN` in your server's secret variables, then test `/options/api/health` and a small `/options/api/opportunities?limit=1` request. The optional `TRADIER_BASE_URL` can be set explicitly to the sandbox URL. Do not paste the token into a browser page or commit it to this repository. Changing Railway variables may trigger a redeploy, so leave that step until deployment is approved.

Bid yield is option bid divided by the underlying share price. The scan chooses the nearest listed expiration and closest out-of-the-money call for each symbol; it does not account for existing contracts, share coverage, fees, or tax. Snapshot history is stored only in the current browser.

Prediction-market semantic research can use its own Responses API model via `RHTC_PREDICTION_RESEARCH_MODEL`. When the provider cannot find the model, the worker tries the configured `RHTC_PREDICTION_RESEARCH_FALLBACK_MODEL` and available built-in alternatives within the existing request limits. Runtime logs identify the attempted model and whether validated reviews were saved.

Model fallback settings are independent of the primary model. OpenAI text workflows use their workflow-specific alternate when configured, then `OPENAI_TEXT_FALLBACK_MODEL`, `gpt-5.4-mini`, and `gpt-5-mini`. Speech uses `OPENAI_TTS_FALLBACK_MODEL` and built-in speech models. Perplexity article analysis uses `PERPLEXITY_FALLBACK_MODEL` and built-in Sonar alternatives. Blank and duplicate settings are skipped. Keep at least one compatible model accessible to each provider project.

## Railway deployment

1. Merge the validated release into `main`. Railway automatically deploys the GitHub revision.
2. Verify the Railway deployment and the **Production dashboard smoke** workflow for that revision.
3. Publish the stable branch at the deployed revision.
4. Sign in over HTTPS and use **Infrastructure Audit** to compare the baseline version with the running commit.

## Test request

Use `POST /batch-analyze` with an active dashboard session from the same host. The shared hourly quota is 100 items:

```json
{
  "items": [
    {
      "id": "rocket-lab",
      "url": "https://www.perplexity.ai/page/example",
      "instructions": "Analyze for the RHTC DS/I framework."
    }
  ],
  "model": "sonar-pro",
  "concurrency": 1,
  "create_pdf": true,
  "report_title": "RHTC Morning Research Report"
}
```

When `create_pdf` is true, the response includes a `pdf_url`. Open that path
on your Railway domain to download the report.

## Security

Keep API keys and account identifiers in private service configuration. Set
`RHTC_ACCOUNT_ALIASES` to a JSON object mapping imported account IDs to their
recognized account names, such as `{"example-id":"Fidelity IRA"}`. Use persistent
`RHTC_DATA_DIR` storage for sign-in limits, session revocations, and the batch quota.


### Dashboard passkey rollout

Passkeys are scoped to `https://dashboard.rhtc2025.com`. Set
`RHTC_PASSKEY_MODE=enroll` and set a private random
`RHTC_PASSKEY_ENROLLMENT_KEY` of at least 32 characters. Open the custom domain's
sign-in page in Safari, enter the enrollment key, and save the passkey in
Apple Passwords. Verify **Sign in with passkey** on each intended device.
After a successful sign-in, set `RHTC_PASSKEY_MODE=required` and remove the
enrollment key. Required mode rejects password sign-ins and password-based
sessions. Keep the Railway volume attached, since it holds the registered
public keys and session signing key. For recovery, an authorized Railway
operator can temporarily reopen enrollment with a new private key and register
a replacement passkey before requiring passkeys again.

## Direct YouTube publishing
The RHTC news-analysis popup can turn its reviewed MP3 and selected series artwork into an MP4, then upload it through the YouTube Data API. The user must choose a visibility and confirm that the audio, title, description, and artwork have been reviewed. The default visibility is private.

For Railway, add these secrets to the service Variables:
- `YOUTUBE_CLIENT_ID`
- `YOUTUBE_CLIENT_SECRET`
- `YOUTUBE_REFRESH_TOKEN`

The refresh token must be authorized for the YouTube upload scope and associated with the intended Rocking Horse Trading Company channel. The Google Cloud project must have YouTube Data API v3 enabled. New or unverified API projects may be restricted to private uploads until Google completes its compliance audit. The upload endpoint is protected by the existing dashboard sign-in. MP4 files are temporary and are deleted after the upload completes.

### Connect YouTube from the dashboard
Open **☰ → Connect YouTube**. Add the callback URL shown on that page to the
Google Cloud web OAuth client's **Authorized redirect URIs**, and set
`YOUTUBE_REDIRECT_URI` in Railway to that exact HTTPS URL. Keep the existing
`YOUTUBE_CLIENT_ID` and `YOUTUBE_CLIENT_SECRET` for that client.
The callback is `/options/api/youtube/callback` on the production dashboard domain.

After consent, RHTC exchanges the code server-side, saves the refresh token encrypted
in its existing SQLite database, and returns to the dashboard with a connection
confirmation. Uploads automatically prefer this saved token over the legacy
`YOUTUBE_REFRESH_TOKEN`. Use persistent `RHTC_DATA_DIR` storage so the connection
survives deployments. Changing the client secret requires reconnecting the channel.
The connection is shared by authorized users of this single-channel dashboard.
Record this flow followed by a confirmed upload for the OAuth verification demo.

See [API cost governance](docs/api-governance.md) for the audit, rates, validation plan and rollback.
