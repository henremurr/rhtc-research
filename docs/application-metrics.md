# Application Metrics and Cost Accounting

Open **Application Metrics and Cost Accounting** from the dashboard menu or **Application Metrics** from Infrastructure Audit. Current is a rolling 15-minute window; monthly, quarterly and annual are Pacific calendar-to-date. All-Time starts when the collector is deployed. Resource gauges and prediction audit cards show the latest available sample; charts and provider totals use the selected period.

The collector aggregates HTTPX requests into five-minute SQLite buckets in RHTC_DATA_DIR/rhtc_application_metrics.sqlite3, flushes approximately every ten seconds and samples Linux container resources every five minutes. Refresh is read-only and does not invoke external research APIs. A bounded queue protects application availability; crashes can lose unflushed events. It records no prompts, credentials, request URLs or response payloads. Existing prediction budgets are independent and are not added to provider totals. Non-HTTPX clients and usage omitted by providers are not fully observable.

## Pricing and billing

Default estimates use the public list rates for [OpenAI GPT-5 mini](https://developers.openai.com/api/docs/models/gpt-5-mini), [Perplexity standard and Fast Search](https://docs.perplexity.ai/docs/getting-started/pricing), and [Railway](https://docs.railway.com/pricing). Railway monthly rates are converted using 730 hours. Estimates cover available resource components and omit unmeasured usage. Set RHTC_METRICS_RATES_JSON to replace the defaults with an operator-approved JSON object with provider names, model names and USD rates. Example schema (illustrative zero placeholders only; do not use as actual pricing):

    {"OpenAI":{"MODEL":{"input_per_million":0,"output_per_million":0,"cached_input_per_million":0}},"Perplexity":{"Search":{"request_only":true,"per_request":0}},"Railway":{"cpu_core_hour":0,"memory_gb_hour":0,"storage_gb_hour":0,"egress_gb":0}}

Omit unknown rates rather than setting them to zero. The collector uses rates in force at observation time; it does not rewrite prior observations. Provider-reported response costs supersede estimates. Cached/reasoning subtotals count only returned detail. Speech, search, tools, subscription fees and taxes may require separate accounting. Railway estimates are sampled container usage, not invoices. No admin billing credentials or invoice reconciliation were introduced; account-wide provider usage remains unavailable until separately authorized and integrated.

PDF preview uses scrollable HTML for mobile; the PDF uses the existing RHTC branded renderer and the selected period/cutoff. Because buffered events may flush after preview, the PDF may include late-arriving observations within that cutoff. No historical pre-deployment values are fabricated.
