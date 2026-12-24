"""Authenticated options dashboard metrics routes."""
from pathlib import Path
import time
from datetime import date, datetime, timezone
from typing import Literal

from app import costs
from fastapi import Header
from pydantic import BaseModel, Field

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import FileResponse, JSONResponse

from app.application_metrics import PERIODS, aggregate, workflow

router = APIRouter()


@router.get("/application-metrics", include_in_schema=False)
def application_metrics_page():
    return FileResponse(Path(__file__).parent / "templates" / "application_metrics.html",
                        media_type="text/html", headers={"Cache-Control": "private, no-store"})


@router.get("/api/application-metrics")
def application_metrics_data(period: str = Query("current")):
    if period not in PERIODS:
        raise HTTPException(400, "Invalid metrics period.")
    try:
        result = aggregate(period)
        from contextlib import closing
        from app.options.news import connect_db, corporate_recovery_summary, corporate_coverage_history, coverage_integrity, acquisition_efficiency
        with closing(connect_db()) as connection:
            result['corporate_news'] = corporate_recovery_summary(connection, result['start'])
            result['corporate_coverage_history'] = corporate_coverage_history(connection, result['start'])
            result['coverage_integrity'] = coverage_integrity(result['corporate_coverage_history'])
            result['acquisition_efficiency'] = acquisition_efficiency(connection,result['start'])
    except Exception as exc:
        raise HTTPException(503, "Metrics storage is temporarily unavailable.") from exc
    return JSONResponse(result, headers={"Cache-Control": "private, no-store"})




class MetricsReportInput(BaseModel):
    period: str
    end: int = Field(ge=0)


@router.post("/api/application-metrics/pdf")
async def metrics_pdf(data: MetricsReportInput):
    import asyncio
    from app.options.api import TickerReportPdfInput, TickerReportPdfSection, create_ticker_report_pdf
    if data.period not in PERIODS or data.end > int(datetime.now(timezone.utc).timestamp()) + 5:
        raise HTTPException(400, "Invalid report period.")
    try:
        report = await asyncio.to_thread(aggregate, data.period, data.end)
    except Exception as exc:
        raise HTTPException(503, "Metrics storage is temporarily unavailable.") from exc

    from contextlib import closing
    from app.options.news import connect_db, corporate_coverage_history, coverage_integrity, acquisition_efficiency
    with closing(connect_db()) as connection:
        coverage = corporate_coverage_history(connection, report['start'], data.end)
        integrity = coverage_integrity(coverage)
        efficiency = acquisition_efficiency(connection,report['start'],data.end)

    def text(value):
        if value is None:
            return "Unavailable"
        if isinstance(value, float):
            return f"{value:,.4f}"
        return str(value)

    def rows(values, keys):
        return "\n".join(" | ".join(text(r.get(k)) for k in keys) for r in values) or "No recorded observations."

    def fields(value):
        return "\n".join(f"{k.replace('_',' ').capitalize()}: {text(v)}" for k,v in value.items())

    def section(title, body):
        # Existing branded PDF renderer has a 50,000-character section limit.
        return TickerReportPdfSection(title=title, text=body[:49000] + ("\nFurther detail available on the dashboard." if len(body)>49000 else ""))

    resources = dict(report.get("resource") or {})
    databases = resources.pop("database_sizes", {})
    prediction = report.get("prediction") or {}
    keys = ("provider","requests","errors","rate_limited","input_tokens","output_tokens","token_known","token_unknown","reported_usd","reported_count","estimated_usd","estimated_count","cost_unknown","avg_ms")
    sections = [
        section("News coverage integrity",fields(integrity)),
        section("News acquisition efficiency",fields(efficiency)+"\nScore = 50 × (new articles + new high-relevance articles) / unique retrieved articles. Search cost only; excludes infrastructure and downstream analysis."),
        section("Scope and accounting coverage", report["scope"]+"\nReport period: "+data.period+"\nCollection began (UTC epoch): "+text(report["collection_started"])+"\nUnknown cost and token counts are not zero; cost amounts are partial subtotals.\nDropped events: "+str(report["dropped_events"])),
        section("Current capacity", fields(resources)),
        section("Period resource statistics", fields(report["resource_summary"])),
        section("Provider consumption and cost", "Provider | Requests | Errors | 429 | Input | Output | Metered | Unmetered | Reported USD | Reported count | Estimated USD | Estimated count | Unknown cost | Mean ms\n"+rows(report["providers"],keys)),
        section("Analytical workflow attribution", "Workflow | Model | Operation | "+ "Provider | Requests | Errors | 429 | Input | Output | Metered | Unmetered | Reported USD | Reported count | Estimated USD | Estimated count | Unknown cost | Mean ms\n"+rows(report["models"],("workflow","model","operation")+keys)),
        section("HTTP application performance", "Route | Requests | Errors | Cancelled | Mean ms | Maximum ms\n"+rows(report["routes"],("operation","requests","errors","cancelled","avg_ms","max_ms"))),
        section("Prediction market intelligence", fields({"state":prediction.get("state"),"checks":prediction.get("check_count"),"audit timestamp":prediction.get("stamp")})+"\n"+fields(prediction.get("efficiency",{}))+"\n"+fields(prediction.get("limits",{}))),
        section("Database and sidecar storage (MiB)",fields(databases)),
        section("Corporate news full-scan coverage", "UTC epoch | Sources | Successful | No recent | Extraction failures | Retrieval failures | Restricted (subset)\n"+rows(coverage,("stamp","total","successful","no_recent","extraction_failed","failed","restricted"))),
        section("Historical resource observations", "UTC epoch | CPU cores | Memory GB | Storage percent\n"+rows(report["resource_history"],("stamp","cpu_cores","memory_gb","storage_pct"))),
        section("Historical provider consumption", "UTC epoch | Provider | Requests | Tokens | Mean ms | Reported USD | Reported count | Estimated USD | Estimated count\n"+rows(report["traffic_history"],("stamp","provider","requests","tokens","avg_ms","reported_usd","reported_count","estimated_usd","estimated_count"))),
    ]
    result = await create_ticker_report_pdf(TickerReportPdfInput(
        symbol="RHTC", title="Application Metrics and Cost Accounting",
        generated_at=datetime.fromtimestamp(data.end,timezone.utc).isoformat(), sections=sections))
    result.headers["Content-Disposition"] = 'attachment; filename="RHTC_Application_Metrics.pdf"'
    return result


@router.get("/research-efficiency", include_in_schema=False)
def research_efficiency_page():
    return FileResponse(Path(__file__).parent / "templates" / "research_efficiency.html",
                        media_type="text/html", headers={"Cache-Control":"private, no-store"})


@router.get("/api/research-efficiency")
def research_efficiency_data(period: str = Query("current")):
    from contextlib import closing
    from app.options.news import connect_db, research_efficiency_dashboard
    if period not in PERIODS:
        raise HTTPException(400,"Invalid metrics period.")
    with closing(connect_db()) as connection:
        result = research_efficiency_dashboard(connection,period,int(datetime.now(timezone.utc).timestamp()))
    return JSONResponse(result,headers={"Cache-Control":"private, no-store"})


@router.post("/api/research-efficiency/pdf")
async def research_efficiency_pdf(data: MetricsReportInput):
    from contextlib import closing
    from app.options.news import connect_db, research_efficiency_dashboard
    from app.options.api import TickerReportPdfInput, TickerReportPdfSection, create_ticker_report_pdf
    if data.period not in PERIODS or data.end > int(datetime.now(timezone.utc).timestamp())+5:
        raise HTTPException(400,"Invalid report period.")
    with closing(connect_db()) as connection:
        d=research_efficiency_dashboard(connection,data.period,data.end)
    def text(v):
        return "Unavailable" if v is None else f"{v:.6f}".rstrip("0").rstrip(".") if isinstance(v,float) else str(v)
    def stamp(v):
        return datetime.fromtimestamp(v,timezone.utc).isoformat() if v else "Not recorded"
    def section(title,body):
        return TickerReportPdfSection(title=title,text=body)
    keys=("scans","score","retrieved","novel","novel_high","novelty_pct","paid_requests","estimated_usd","cost_known","elapsed_seconds","high_relevance_new_per_paid_request","estimated_usd_per_high_relevance_new")
    def rows(records):
        return "\n".join(stamp(r["stamp"])+" | "+" | ".join(text(r.get(k)) for k in keys) for r in records) or "No recorded observations."
    headings="UTC time | "+" | ".join(k.replace("_"," ") for k in keys)
    sections=[
        section("Reporting scope",f"Period: {data.period}\nStart: {stamp(d['start'])}\nEnd: {stamp(d['end'])}\nCollection began: {stamp(d['collection_started'])}\n"+d["note"]),
        section("Research acquisition efficiency","\n".join(k.replace("_"," ").capitalize()+": "+text(d["summary"][k]) for k in keys)+"\nRAES = 50 × (new articles + new high-relevance articles) / unique retrieved articles."),
        section("Historical trend observations",headings+"\n"+rows(d["history"])),
        section("Recent completed scans (up to 100)",headings+"\n"+rows(d["recent_scans"]))
    ]
    result=await create_ticker_report_pdf(TickerReportPdfInput(symbol="RHTC",title="Research Acquisition Efficiency",generated_at=stamp(data.end),sections=sections))
    result.headers["Content-Disposition"]='attachment; filename="RHTC_Research_Efficiency.pdf"'
    return result




@router.get("/api-costs", include_in_schema=False)
def cost_page():
    return FileResponse(Path(__file__).parent / "templates" / "costs.html",
                        headers={"Cache-Control": "private, no-store"})


@router.get("/api/costs")
def cost_report():
    return JSONResponse(costs.report(), headers={"Cache-Control": "private, no-store"})


@router.put("/api/costs")
def update_costs(policy: costs.Policy, x_rhtc_action: str = Header("")):
    if x_rhtc_action != "update-costs" or policy.override_until > time.time()+3600:
        raise HTTPException(400, "Use the dashboard to change policy or override for up to one hour.")
    costs.save(policy)
    return cost_report()


class DailyBill(BaseModel):
    day: date
    provider: Literal["OpenAI", "Perplexity"]
    usd: float = Field(ge=0, allow_inf_nan=False)


@router.post("/api/costs/billing")
def reconcile(bill: DailyBill, x_rhtc_action: str = Header("")):
    if x_rhtc_action != "update-costs" or bill.day >= datetime.now(timezone.utc).date():
        raise HTTPException(400, "Enter a closed UTC billing day.")
    with costs.ledger(True) as db:
        db.execute("INSERT INTO billing VALUES (?,?,?,?)",
                   (time.time(), bill.day.isoformat(), bill.provider, bill.usd))
    return cost_report()


class CostCSVInput(BaseModel):
    files: list[str] = Field(min_length=1,max_length=16)
    confirm: bool = False
    token: str | None = Field(default=None,max_length=64)


@router.post("/api/costs/import")
def import_cost_csv(data: CostCSVInput,x_rhtc_action: str = Header("")):
    from app import cost_csv
    if x_rhtc_action!="update-costs":
        raise HTTPException(400,"Use the API Cost dashboard.")
    try:
        result=cost_csv.preview_or_save(data.files,data.confirm,data.token)
    except (ValueError, OverflowError) as exc:
        raise HTTPException(422,str(exc)) from None
    return JSONResponse(result,headers={"Cache-Control":"private, no-store"})


@router.get("/api/costs/periods")
def cost_periods(end: date | None = Query(None)):
    from app import cost_csv
    try:
        result=cost_csv.summary(end)
    except (ValueError, OverflowError) as exc:
        raise HTTPException(422,str(exc)) from None
    return JSONResponse(result,headers={"Cache-Control":"private, no-store"})


@router.get("/api/costs/model-diagnostics")
@workflow("OpenAI Model Diagnostics")
async def openai_model_diagnostics():
    from app.model_diagnostics import catalog
    return JSONResponse(await catalog(), headers={"Cache-Control": "private, no-store"})


class ModelProbeInput(BaseModel):
    model: str = Field(min_length=1, max_length=100)
    confirm: Literal[True]


@router.post("/api/costs/model-diagnostics/test")
@workflow("OpenAI Model Diagnostics")
async def openai_model_probe(data: ModelProbeInput, x_rhtc_action: str = Header("")):
    from app.model_diagnostics import candidates, probe
    if x_rhtc_action != "update-costs" or data.model not in candidates():
        raise HTTPException(400, "Select a configured model and confirm one paid test.")
    return JSONResponse(await probe(data.model), headers={"Cache-Control": "private, no-store"})
