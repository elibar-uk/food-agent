import os
from typing import List
from functools import lru_cache

from dotenv import load_dotenv
from google import genai


load_dotenv()


def _parse_candidate_models() -> List[str]:
    """Return ordered model candidates from env, or sensible defaults."""
    models_raw = os.getenv("HEALTH_AGENT_MODELS", "").strip()
    if models_raw:
        models = [model.strip() for model in models_raw.split(",") if model.strip()]
        if models:
            return models

    primary = os.getenv("HEALTH_AGENT_MODEL", "gemini-2.0-flash").strip()
    return [primary, "gemini-1.5-flash"]


def _is_capacity_error(error: Exception) -> bool:
    text = str(error).lower()
    return (
        "503" in text
        or "429" in text
        or "unavailable" in text
        or "high demand" in text
        or "resource_exhausted" in text
        or "quota exceeded" in text
    )


@lru_cache(maxsize=1)
def get_model_name() -> str:
    """
    Pick the first healthy model from HEALTH_AGENT_MODELS.

    If checks cannot run (missing key/network), fall back to the first candidate.
    """
    candidates = _parse_candidate_models()
    if len(candidates) == 1:
        return candidates[0]

    api_key = os.getenv("GOOGLE_API_KEY", "").strip()
    if not api_key:
        return candidates[0]

    try:
        client = genai.Client(api_key=api_key)
    except Exception:
        return candidates[0]

    capacity_or_quota_failures = 0
    last_error = None

    for model in candidates:
        try:
            client.models.generate_content(model=model, contents="ping")
            return model
        except Exception as error:
            last_error = error
            if _is_capacity_error(error):
                capacity_or_quota_failures += 1
            continue

    if capacity_or_quota_failures == len(candidates):
        raise RuntimeError(
            "All configured Gemini models failed with capacity/quota errors. "
            "Update GOOGLE_API_KEY/billing or change HEALTH_AGENT_MODELS."
        ) from last_error

    return candidates[0]
