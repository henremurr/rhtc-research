"""Model candidates and bounded retries for provider model changes."""

import logging
import os

logger = logging.getLogger(__name__)
TEXT_MODELS = ("gpt-5.4-mini", "gpt-5-mini")


def model_candidates(*models):
    return tuple(dict.fromkeys(model.strip() for model in models if model and model.strip()))


def text_models(primary, fallback=None):
    return model_candidates(primary, fallback, os.getenv("OPENAI_TEXT_FALLBACK_MODEL"), *TEXT_MODELS)


def analysis_model():
    return model_candidates(os.getenv("OPENAI_ANALYSIS_MODEL"), os.getenv("OPENAI_MODEL"), "gpt-5-mini")[0]


def model_unavailable(error):
    return getattr(error, "status_code", None) == 404 or getattr(error, "code", None) == "model_not_found"


async def try_models(models, request, *, workflow, retry_server_errors=False):
    for index, model in enumerate(models):
        try:
            return await request(model)
        except Exception as error:
            status = getattr(error, "status_code", None)
            retryable = model_unavailable(error) or (
                retry_server_errors and isinstance(status, int) and 500 <= status < 600
            )
            if not retryable or index == len(models) - 1:
                raise
            logger.warning("%s model %s failed (status=%s, request_id=%s). Retrying with %s.",
                           workflow, model, status, getattr(error, "request_id", None), models[index + 1])
    raise ValueError("No model candidates configured")


async def response_with_fallback(client, *, workflow, model=None, fallback_variable=None,
                                 reasoning=None, retry_server_errors=False, **options):
    models = text_models(model or analysis_model(), os.getenv(fallback_variable) if fallback_variable else None)

    async def request(candidate):
        model_options = {}
        if reasoning and candidate.startswith(("gpt-5", "o")):
            model_options["reasoning"] = reasoning
        return await client.responses.create(model=candidate, **model_options, **options)

    return await try_models(models, request, workflow=workflow, retry_server_errors=retry_server_errors)
