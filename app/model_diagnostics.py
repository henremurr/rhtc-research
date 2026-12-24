"""Read-only OpenAI catalog and explicitly authorized, bounded generation probe."""
import asyncio
import os
import re
from collections import deque
from datetime import datetime, timezone
from threading import Lock

from app.model_fallbacks import analysis_model, text_models

_recent = deque(maxlen=100)
_recent_lock = Lock()
_probe_lock = asyncio.Lock()
PROBE_MAX_OUTPUT = 128


def stamp():
    return datetime.now(timezone.utc).isoformat()


def safe_code(value):
    return value if isinstance(value, str) and re.fullmatch(r"[a-z][a-z0-9_]{0,63}", value) else None


def safe_request_id(value):
    return value if isinstance(value, str) and re.fullmatch(r"req_[A-Za-z0-9_-]{1,128}", value) else None


def failure(error):
    return {"status": getattr(error, "status_code", None),
            "code": safe_code(getattr(error, "code", None)),
            "request_id": safe_request_id(getattr(error, "request_id", None))}


def record_http_error(workflow, model, status, code, request_id):
    """Store only bounded diagnostic identifiers; never prompts, messages or keys."""
    row = {"time": stamp(), "workflow": workflow, "model": model, "status": status,
           "code": safe_code(code), "request_id": safe_request_id(request_id)}
    with _recent_lock:
        _recent.appendleft(row)


def recent_errors():
    with _recent_lock:
        return list(_recent)


def candidates():
    return text_models(analysis_model())


def client():
    from openai import AsyncOpenAI
    return AsyncOpenAI(api_key=os.environ["OPENAI_API_KEY"], timeout=30, max_retries=0)


async def catalog():
    result = {"checked_at": stamp(), "candidates": list(candidates()), "models": [],
              "recent_errors": [], "status": "not_configured", "failure": None}
    if os.getenv("OPENAI_API_KEY"):
        try:
            async with client() as api:
                page = await api.models.list()
                async for item in page:
                    retirement = getattr(item, "shutdown_date", None)
                    if not isinstance(retirement, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", retirement):
                        retirement = None
                    result["models"].append({"id": item.id, "shutdown_date": retirement})
            result["models"].sort(key=lambda model: model["id"])
            result["status"] = "ok"
        except Exception as exc:
            result["status"] = "failed"
            result["failure"] = failure(exc)
            result["models"] = []
    result["recent_errors"] = recent_errors()
    return result


async def probe(model):
    # No user data, web search, fallback, automatic retry or budget override.
    if model not in candidates():
        return {"status": "not_configured", "model": model}
    if not os.getenv("OPENAI_API_KEY"):
        return {"status": "not_configured", "model": model}
    if _probe_lock.locked():
        return {"status": "busy", "model": model}
    async with _probe_lock:
        options = {"reasoning": {"effort": "low"}} if model.startswith(("gpt-5", "o")) else {}
        try:
            async with client() as api:
                reply = await api.responses.create(model=model, input="Reply with OK.",
                    max_output_tokens=PROBE_MAX_OUTPUT, store=False, **options)
            usage = getattr(reply, "usage", None)
            complete = getattr(reply, "status", None) == "completed" and bool(getattr(reply, "output_text", "").strip())
            return {"status": "success" if complete else "incomplete", "model": model,
                    "request_id": safe_request_id(getattr(reply, "_request_id", None)),
                    "input_tokens": getattr(usage, "input_tokens", None),
                    "output_tokens": getattr(usage, "output_tokens", None)}
        except Exception as exc:
            info = failure(exc)
            return {"status": "failed", "model": model, "http_status": info["status"],
                    "code": info["code"], "request_id": info["request_id"]}
