# Prediction Market Scheduler
Open Prediction Market Intelligence → Schedule & market size (also available in Other Reports). Select Polymarket, Kalshi, or All providers (both) and Run market scan now. Manual discovery is independent of automatic enablement, and concurrent/queued scans are reused. AI research can be started separately and continues to honor the existing request/token budgets and emergency pause.

Save the independent automatic enablement and interval for each provider (1–48 hours), the AI research interval (15–1440 minutes), and the minimum reported 24-hour volume (1–100,000,000). Defaults preserve the existing 10-hour discovery interval, 15-minute research interval, and 30,000 volume floor. Discovery polls for due work every 15 minutes; research polls once a minute. Times are earliest eligibility, not exact clock appointments. Longer discovery intervals can make results stale for other research modules.

Settings and the last research attempt persist on the existing Railway data volume. A new catalog scan pins its minimum for the full scan, including resumptions. Changing settings never deletes historical data; existing completed catalog results remain visible until replaced. Provider-reported volume units differ. Pausing prevents future automatic discovery/research, not work already running or separately controlled shadow quotes and maintenance. No new paid services or orders are introduced.

The status cards show last completed catalog, count, pinned floor, next eligible attempt and AI request usage. Existing passkey authentication protects read/write endpoints; mutations require the scheduler action header. To revert application code, deploy the prior stable build; the scheduler settings database is additive and does not change historical records.

## Check progress

While visible, the scheduler refreshes status every 15 seconds. Compare the page count and last update across refreshes. A stalled-update warning calls for inspection. Avoid restarting a scan solely because the previous completed catalog is still visible. Compare the active floor with the completed floor before investigating a change in counts. On the markets page, expand **AI Research Briefing** for ranked saved results. Check the research timestamp and the provider resolution rules independently of discovery progress.
