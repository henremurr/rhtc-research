"""Authenticated options dashboard metrics routes."""
from pathlib import Path

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import FileResponse, JSONResponse

from app.application_metrics import PERIODS, aggregate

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
    except Exception as exc:
        raise HTTPException(503, "Metrics storage is temporarily unavailable.") from exc
    return JSONResponse(result, headers={"Cache-Control": "private, no-store"})
