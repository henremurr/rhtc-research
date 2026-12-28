from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from typing import Any

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse

from app.application_metrics import RequestMetricsMiddleware, collector, workflow as metric_workflow
from app.options.metrics_routes import router as metrics_router
from app.models import BatchRequest
from app.options.api import app as options_app, dashboard_authenticated
from app.options.security_state import charge_limit
from app.legal import router as legal_router
from app.options.news import start_daily_news_scheduler
from app.options.kalshi_ingestion import scheduler as kalshi_scheduler
from app.options.kalshi_metadata_sync import scheduler as kalshi_metadata_scheduler
from app.options.kalshi_quote_refresh import scheduler as kalshi_quote_scheduler
from app.options.prediction_health import scheduler as prediction_health_scheduler
from app.options.prediction_markets import maintenance_scheduler as prediction_maintenance_scheduler, catalog_scheduler as prediction_catalog_scheduler
from app.options.prediction_markets import router as prediction_router, page_router as prediction_page_router, scheduler as prediction_scheduler, research_scheduler as prediction_research_scheduler

from app.perplexity_client import analyze_one
from app.reporting import create_pdf, is_batch_report_filename
from app.three_peaks import (
    classify_pillar,
    extract_symbols,
    infer_assessment,
    infer_materiality,
)


app = FastAPI(
    title="RHTC Research API",
    version="1.0.0",
    description="Three Peaks batch research, classification, and PDF reporting.",
    docs_url=None, redoc_url=None, openapi_url=None,
)
options_app.include_router(prediction_router)
options_app.include_router(prediction_page_router)
from app.options.prediction_schedule import router as prediction_schedule_router
options_app.include_router(prediction_schedule_router)
options_app.include_router(metrics_router)
app.mount("/options", options_app)
app.add_middleware(RequestMetricsMiddleware)
app.include_router(legal_router)


PUBLIC_PATHS = {"/", "/health", "/favicon.ico", "/apple-touch-icon.png",
                "/apple-touch-icon-precomposed.png", "/about", "/privacy", "/terms"}


DASHBOARD_CSP = (
    "base-uri 'none'; object-src 'none'; frame-ancestors 'self'; "
    "form-action 'self'; script-src 'self'; script-src-attr 'none'"
)


@app.middleware("http")
async def protect_research_api_and_redirect_dashboard(request: Request, call_next):
    path = request.url.path
    is_dashboard = path == "/options" or path.startswith("/options/")
    if not is_dashboard and (path not in PUBLIC_PATHS or request.method not in {"GET", "HEAD"}):
        if not await asyncio.to_thread(dashboard_authenticated, request):
            return JSONResponse({"detail": "Sign in to use the RHTC Research API."}, status_code=401)
        response = await call_next(request)
        response.headers["Cache-Control"] = "private, no-store"
        return response
    dashboard_page = path in {"/options", "/options/"} or (
        path.startswith("/options/")
        and path.split("/")[2] not in {"api", "auth", "static"}
    )
    browser_root = path == "/" and "text/html" in request.headers.get("accept", "")
    if (
        request.url.hostname == "rhtc-research-production-3320.up.railway.app"
        and request.method in {"GET", "HEAD"}
        and (browser_root or dashboard_page)
    ):
        destination = request.url.replace(scheme="https", netloc="dashboard.rhtc2025.com")
        return RedirectResponse(str(destination), status_code=302)
    return await call_next(request)


@app.middleware("http")
async def apply_html_content_security_policy(request: Request, call_next):
    response = await call_next(request)
    if response.headers.get("content-type", "").split(";", 1)[0] == "text/html":
        if "Content-Security-Policy" not in response.headers:
            response.headers["Content-Security-Policy"] = DASHBOARD_CSP
    return response


@app.on_event("startup")
async def start_news_scheduler() -> None:
    from app.options.strategic_calendar_feeds import scheduler as calendar_scheduler
    from app import costs, application_metrics
    application_metrics._enabled = True
    application_metrics.install_http_observers()
    token = costs.scheduled.set(True)
    app.state.calendar_scheduler = asyncio.create_task(calendar_scheduler())
    app.state.metrics_collector = asyncio.create_task(collector())
    app.state.news_scheduler = start_daily_news_scheduler()
    from app.options.govinfo import scheduler as govinfo_scheduler
    app.state.govinfo_scheduler = asyncio.create_task(govinfo_scheduler())
    from app.options.edgar import scheduler as edgar_scheduler
    app.state.edgar_scheduler = asyncio.create_task(edgar_scheduler())
    from app.options.lobbying import scheduler as lobbying_scheduler
    app.state.lobbying_scheduler = asyncio.create_task(lobbying_scheduler())
    from app.options.usaspending import scheduler as usaspending_scheduler
    app.state.usaspending_scheduler = asyncio.create_task(usaspending_scheduler())
    from app.options.strategic_signals import scheduler as strategic_signal_scheduler
    app.state.strategic_signal_scheduler = asyncio.create_task(strategic_signal_scheduler())
    app.state.prediction_scheduler = asyncio.create_task(prediction_scheduler())
    app.state.kalshi_scheduler = asyncio.create_task(kalshi_scheduler())
    if os.getenv("RHTC_KALSHI_SHADOW_SYNC","0") == "1":
        app.state.kalshi_metadata_scheduler = asyncio.create_task(kalshi_metadata_scheduler())
        app.state.kalshi_quote_scheduler = asyncio.create_task(kalshi_quote_scheduler())
    app.state.prediction_research_scheduler = asyncio.create_task(prediction_research_scheduler())
    app.state.prediction_health_scheduler = asyncio.create_task(prediction_health_scheduler())
    app.state.prediction_maintenance_scheduler = asyncio.create_task(prediction_maintenance_scheduler())
    app.state.prediction_catalog_scheduler = asyncio.create_task(prediction_catalog_scheduler())
    costs.scheduled.reset(token)


@app.on_event("shutdown")
async def stop_prediction_scheduler():
    tasks = [getattr(app.state, name, None) for name in ("strategic_signal_scheduler", "usaspending_scheduler", "lobbying_scheduler", "edgar_scheduler", "govinfo_scheduler", "calendar_scheduler", "prediction_scheduler", "prediction_research_scheduler", "prediction_health_scheduler", "prediction_maintenance_scheduler", "prediction_catalog_scheduler", "kalshi_scheduler", "kalshi_metadata_scheduler", "kalshi_quote_scheduler")]
    tasks = [task for task in tasks if task]
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)
    metrics = getattr(app.state, "metrics_collector", None)
    if metrics:
        metrics.cancel()
        await asyncio.gather(metrics, return_exceptions=True)

HOLDINGS_PATH = Path("config/holdings.json")
REPORT_DIR = Path("reports")


def load_holdings() -> dict[str, list[str]]:
    if HOLDINGS_PATH.exists():
        return json.loads(HOLDINGS_PATH.read_text(encoding="utf-8"))
    return {"AI/I": [], "EFM/I": [], "DS/I": [], "Other": []}


@app.get("/")
async def root(request: Request):
    if "text/html" in request.headers.get("accept", ""):
        return RedirectResponse("/options/", status_code=303)
    return {"status": "running", "service": "RHTC Research API", "version": "1.0.0"}


APP_ICON_DIR = Path(__file__).parent / "options" / "static"


def app_icon(filename: str, media_type: str) -> FileResponse:
    return FileResponse(
        APP_ICON_DIR / filename,
        media_type=media_type,
        headers={"Cache-Control": "public, max-age=86400"},
    )


@app.get("/favicon.ico")
async def favicon():
    return app_icon("favicon.ico", "image/x-icon")


@app.get("/apple-touch-icon.png")
async def apple_touch_icon():
    return app_icon("apple-touch-icon.png", "image/png")


@app.get("/apple-touch-icon-precomposed.png")
async def apple_touch_icon_precomposed():
    return app_icon("apple-touch-icon-precomposed.png", "image/png")


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "running"}


@app.get("/holdings")
async def holdings() -> dict[str, list[str]]:
    return load_holdings()


@app.post("/batch-analyze")
@metric_workflow("Three Peaks batch analysis")
async def batch_analyze(request: BatchRequest) -> dict[str, Any]:
    if not os.getenv("PERPLEXITY_API_KEY"):
        raise HTTPException(
            status_code=500,
            detail="PERPLEXITY_API_KEY is not configured in Railway",
        )

    if not await asyncio.to_thread(charge_limit, "batch-analysis", len(request.items), 100, 3600):
        raise HTTPException(429, "The hourly batch research quota has been reached.")

    semaphore = asyncio.Semaphore(request.concurrency)
    async with httpx.AsyncClient(timeout=240.0) as client:
        results = await asyncio.gather(
            *[
                analyze_one(client, item, request.model, semaphore)
                for item in request.items
            ],
            return_exceptions=True,
        )

    holdings_data = load_holdings()
    completed: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []

    for item, result in zip(request.items, results):
        if isinstance(result, Exception):
            errors.append(
                {"id": item.id, "url": str(item.url), "error": "The research provider could not complete this item."}
            )
            continue

        parsed = result.get("parsed") or {}
        raw = result.get("raw_analysis", "")
        combined_text = json.dumps(parsed) + "\n" + raw

        record = {
            "id": item.id,
            "url": str(item.url),
            "headline": parsed.get("headline", ""),
            "summary": parsed.get("summary", raw),
            "pillar": parsed.get("pillar") or classify_pillar(combined_text),
            "materiality_tier": parsed.get("materiality_tier")
            or infer_materiality(combined_text),
            "assessment": parsed.get("assessment")
            or infer_assessment(combined_text),
            "affected_symbols": parsed.get("affected_symbols")
            or extract_symbols(combined_text, holdings_data),
            "key_facts": parsed.get("key_facts", []),
            "strategic_significance": parsed.get("strategic_significance", []),
            "risks": parsed.get("risks", []),
            "citations": result.get("citations", []),
            "usage": result.get("usage", {}),
        }
        completed.append(record)

    pdf_url = None
    if request.create_pdf and completed:
        report_path = await asyncio.to_thread(create_pdf, request.report_title, completed, REPORT_DIR)
        pdf_url = f"/reports/{report_path.name}"

    return {
        "requested": len(request.items),
        "completed": len(completed),
        "failed": len(errors),
        "results": completed,
        "errors": errors,
        "pdf_url": pdf_url,
    }


@app.get("/reports/{filename}")
async def download_report(filename: str):
    if not is_batch_report_filename(filename):
        raise HTTPException(status_code=404, detail="Report not found")
    path = REPORT_DIR / filename
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Report not found")
    return FileResponse(path, media_type="application/pdf", filename=filename)

