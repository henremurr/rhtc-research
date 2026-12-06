# Economic outcomes and consensus

The strategic calendar records national economic figures from the original BLS and BEA releases. These are the figures market participants received on the publication date. Later statistical revisions may differ.

| Official release | Stored headline figures |
| --- | --- |
| BLS Consumer Price Index | Headline and core monthly and annual percentage changes |
| BLS Producer Price Index | Headline monthly and annual final-demand percentage changes |
| BLS Employment Situation | Change in nonfarm payroll employment and the unemployment rate |
| BLS Job Openings and Labor Turnover | National job openings, from the release table in thousands |
| BEA Gross Domestic Product | Real GDP at an annualized quarterly rate, matched to the advance, second, or third estimate |
| BEA Personal Income and Outlays | Headline and core monthly and annual PCE price changes |

The outcome refresh checks exact release dates and publication times against official archived releases. The BEA also requires the same reference period. A missed, canceled, unsupported, or ambiguous release has no inferred outcome. For a fresh database, the scheduler checks past calendar records up to one year old in bounded batches.

## Survey consensus

Set the optional Railway service secret `RHTC_ECONOMIC_CALENDAR_TE_CREDENTIALS` to a Trading Economics credential entitled to read the U.S. economic calendar. Permit HTTPS access to `api.tradingeconomics.com` from the service. The credential travels only in the provider's Authorization header. Official actuals can be acquired without a Trading Economics account. The BLS and BEA release sources require outbound access to `www.bls.gov` and `www.bea.gov`.

The scheduler captures the provider's survey Forecast field before the start of the release day in New York. It checks release dates, keeps the observation time and reference period, and compares only compatible metrics and units. An omitted survey, a forecast for another period, or a release before forecast collection produces no surprise calculation. Historical releases before forecast collection may have actuals only.

The difference is actual minus consensus, in percentage points or jobs. The sign indicates whether the figure was above or below expectations. It carries no automatic investment implication.

## Validation

Run `python -m unittest discover -s tests -p test_strategic_calendar_outcomes.py -v` from the checkout. Fixtures cover publication timing, revisions, unit normalization, exact-date acquisition, forecast matching, and a concurrent reschedule. The live smoke used the application clients on an isolated SQLite database. It fetched both official calendars and persisted CPI, PPI, employment, unemployment, JOLTS, GDP, and PCE figures. Live forecast validation requires the service's entitled credential.
