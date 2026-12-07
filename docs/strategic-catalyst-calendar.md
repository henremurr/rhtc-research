# Strategic Catalyst Calendar

Open **Strategic Catalyst Calendar** below the review account selector, or use `/options/#review-catalysts` to open it directly. Month is the default on the first visit. Switch to Week, Day, or List at any time. The month and year fields jump directly to a date range, and Today returns to the latest review date. On touch screens, swipe the calendar left or right to move between periods. This tab remembers the view, date and filters.

Filters accept multiple selections within a group and combine across groups. With **All Accounts** selected in Dashboard Review, choose one or more accounts in the calendar filters. When an event matches multiple accounts, its details let you switch between their exposures. Public event and market observations are shared. Holdings, watchlist exposure, and displayed security reactions are scoped to the selected account. **Add to Suggested Tracking** saves a draft for that account. Accept the draft in Suggested Tracking to create a rule.

## Sources and outcomes

The source panel shows the last successful read for each feed. The scheduler checks hourly and refreshes schedules at six-hour intervals. The authenticated **Refresh calendars** button can request an earlier check, with at least five minutes between attempts for each source. A fetch or parse error keeps previously stored records and marks the feed stale or unavailable.

- Macro schedule coverage includes FOMC, BLS and BEA. Outcomes come from date-verified Federal Reserve statements, the BLS archived CPI, PPI, Employment Situation and JOLTS releases, and BEA GDP and Personal Income and Outlays releases. The calendar schedule alone records an expected date. Published figures are specific to the cited release and can differ from revised time series.
- AI/I includes the official NVIDIA GTC opening date. EFM/I includes EIA's Short-Term Energy Outlook and Weekly Petroleum Status Report, FERC commission meetings, NRC meetings, and relevant DOE events. EIA petroleum reporting uses the published weekly recurrence and explicit holiday overrides. DS/I includes exact NASA launch dates, dated mission briefings, and official NASA contract announcements. An announcement uses its publication date. A month, season, or year is too broad to calendar as a specific day.
- Trading Economics can supply pre-release consensus for supported U.S. metrics when the server has `RHTC_ECONOMIC_CALENDAR_TE_CREDENTIALS` and access to `api.tradingeconomics.com`. The scheduler records the provider consensus and its observation time before the release. Only comparable measures are used to calculate a surprise. Historical events without a saved pre-release observation continue to show the verified actual where available.

See the [economic outcome acquisition notes](strategic-calendar-economic-outcomes.md) for release definitions and consensus matching rules.

## Market evidence

Historical cards show green, red, or white dots for positive, negative, or flat close-to-close moves. The comparison uses the previous trading close and the first trading close on or after the event date. Ticker events use stock closes. Events without a ticker use the equally weighted average of the S&P 500, Nasdaq Composite, and NYSE Composite. Future events and dates with missing prices remain unmarked.

Historical security reactions require a verified outcome with an eligible release date. The scheduler takes a bounded set of watchlist tickers and reads explicit adjusted daily closes. The dashboard reports changes from the last pre-release close to the 1st, 5th and 20th subsequent trading-session closes. SPY provides the trading-session alignment and benchmark. Excess return is in percentage points. Incomplete windows stay pending, and price changes measure association.

Prediction evidence comes from completed local Polymarket and Kalshi snapshots. Candidates require a close match to a dated public catalyst. The dashboard retains each provider's timestamp, market deadline, and rules. The stricter cross-provider comparison checks normalized terms and deadlines. These observations support research and monitoring. Forward Intelligence and Ask Three Peaks keep them separate from verified outcomes and scoring inputs.

## Development and operations

Use Python 3.12 and install `requirements.txt` plus pytest. Run `python -m pytest -q tests`, `node --check app/options/static/dashboard-review.js`, and `python -m app.options.prediction_execution_audit`. The targeted CI workflow also runs the calendar and dashboard regression suites. The full suite exercises account scope, source failures and rescheduling, fresh prediction evidence, and protected routes. The earlier 13 full-suite failures were corrected in fixtures and expectations covering options, news deduplication, and the single-use X publishing approval flow.

The calendar worker uses the application's persistent SQLite data directory. `RHTC_CALENDAR_SYNC=0` disables the calendar scheduler and `RHTC_CALENDAR_REACTIONS=0` disables only reaction processing. Live source access depends on the runtime's outbound policy. Reaction analytics need `query2.finance.yahoo.com`. Source and price failures leave records pending for a subsequent pass. Keep provider credentials in server-side environment settings.

Railway deploys the production branch. After merging, check the Railway deployment record for the merge SHA and a successful deployment. Run or inspect **Production dashboard smoke** in GitHub Actions to verify the production health response, sign-in page, and rejection of unauthenticated dashboard review and refresh requests.
