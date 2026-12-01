import json
import logging
import os
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from google import genai
from google.genai import types
from google.genai.errors import APIError

from core.database import get_all_state, upsert_item, upsert_rule

logger = logging.getLogger("proactive-agent")

# Fallback chain ordered from newest/fastest Flash model down to older stable Flash models
PREFERRED_FLASH_MODELS = [
    "gemini-2.5-flash",
    "gemini-2.0-flash",
    "gemini-2.0-flash-lite",
]


def _get_client() -> genai.Client:
    # Explicitly pass v1beta so newer Flash models and AFC tools resolve cleanly
    return genai.Client(
        api_key=os.environ["GEMINI_API_KEY"],
        http_options={"api_version": "v1beta"},
    )


def _get_candidate_models(client: genai.Client) -> list[str]:
    """
    Discovers available generateContent models for this API key and returns
    an ordered list of Flash candidates to try (with automatic fallback on 503).
    """
    available = set()
    try:
        for m in client.models.list():
            actions = getattr(m, "supported_actions", None) or []
            if "generateContent" in actions:
                available.add(m.name.replace("models/", ""))
    except Exception as exc:
        logger.warning("Could not list models (%s); using default fallback chain.", exc)
        return PREFERRED_FLASH_MODELS

    candidates = [m for m in PREFERRED_FLASH_MODELS if m in available]

    for name in sorted(available):
        if "flash" in name and "tts" not in name and "image" not in name and name not in candidates:
            candidates.append(name)

    return candidates or PREFERRED_FLASH_MODELS


def _generate_with_fallback(
    client: genai.Client,
    contents: str,
    config: types.GenerateContentConfig,
):
    """Tries candidate models in order, falling back cleanly if a model returns 503 UNAVAILABLE."""
    last_error = None
    for model_name in _get_candidate_models(client):
        try:
            return client.models.generate_content(
                model=model_name,
                contents=contents,
                config=config,
            )
        except APIError as exc:
            last_error = exc
            if exc.code in (404, 429, 503):
                logger.warning("Model %s returned %s; trying next fallback...", model_name, exc.code)
                continue
            raise
    raise last_error


# --- TOOLS EXPOSED TO GEMINI ---
def update_item_attributes(item_name: str, category: str, attributes_json: str) -> str:
    """
    Create or update a tracked personal item (e.g., 'My Car', 'Balcony Plants') with JSON attributes.
    Example attributes_json: '{"odometer_km": 144200}' or '{"last_wash_date": "2026-12-01"}'.
    """
    attrs = json.loads(attributes_json)
    result = upsert_item(item_name, category, attrs)
    return json.dumps(result)


def save_watch_rule(
    rule_name: str,
    item_name: str,
    trigger_type: str,
    condition_json: str,
    cooldown_hours: int = 48,
    active: bool = True,
) -> str:
    """
    Create or update a proactive watch rule.
    trigger_type must be 'mileage_interval', 'weather_window', or 'scheduled_time'.
    - For 'mileage_interval': {"interval_km": int, "warn_before_km": int}
    - For 'weather_window': {"min_temp_now_c": float, "forecast_drop_below_c": float, "hours_ahead": 48}
    - For 'scheduled_time': {"remind_at": "YYYY-MM-DDTHH:MM:SS+02:00", "message": "What to remind the user about"}
      (Use item_name='General' if the reminder is not tied to a specific tracked item.
       If the user gives a day like 'Friday' without an exact hour, default to 09:00 local time.)
    """
    cond = json.loads(condition_json)
    result = upsert_rule(rule_name, item_name, trigger_type, cond, cooldown_hours, active)
    return json.dumps(result)


def chat_with_assistant(user_message: str, weather_summary: dict[str, Any]) -> str:
    """Handles free-text user updates, queries, reminders, and rule creation via Gemini AFC."""
    client = _get_client()
    state = get_all_state()
    local_now = datetime.now(ZoneInfo("Europe/Helsinki"))
    now_str = local_now.strftime("%A, %Y-%m-%d %H:%M %Z (UTC%z)")

    system_prompt = (
        "You are a concise, practical proactive personal assistant. "
        "When the user mentions new facts about their life, car, home, or habits, "
        "call `update_item_attributes` to persist those attributes. "
        "When the user asks you to watch for a condition (like weather or mileage), call `save_watch_rule`. "
        "When the user says things like 'remember gift on Friday' or 'remind me tomorrow at 15:00', "
        "call `save_watch_rule` with trigger_type='scheduled_time' and confirm the exact date and time. "
        "Always confirm what you updated clearly and briefly.\n\n"
        f"Current local date and time: {now_str}\n"
        f"Current tracked state: {json.dumps(state)}\n"
        f"Current 48h weather summary: {json.dumps(weather_summary)}"
    )

    config = types.GenerateContentConfig(
        system_instruction=system_prompt,
        tools=[update_item_attributes, save_watch_rule],
        temperature=0.2,
    )

    try:
        response = _generate_with_fallback(client, user_message, config)
        return response.text or "Updated."
    except APIError as exc:
        logger.error("All Gemini models failed: %s", exc)
        return (
            "Gemini is temporarily overloaded (503 high demand). "
            "Your existing items and rules are still safe—please try sending that message again in a minute."
        )


def format_proactive_alert(triggered_item: dict[str, Any]) -> str:
    """Turns a deterministic rule trigger into a friendly, actionable notification."""
    rule = triggered_item["rule"]
    item = triggered_item["item"]
    reason = triggered_item["reason"]

    # Deterministic fallback text in case Gemini is temporarily overloaded during a background check
    fallback_text = f"Reminder ({rule['name']} — {item['name']}): {reason}"

    try:
        client = _get_client()
        prompt = (
            "Write a short, friendly 2-sentence proactive reminder notification for the user. "
            "Include the concrete reason and suggest an immediate next action. Do not use markdown headers.\n\n"
            f"Triggered rule: {json.dumps(triggered_item)}"
        )
        response = _generate_with_fallback(
            client,
            prompt,
            types.GenerateContentConfig(temperature=0.4),
        )
        return response.text or fallback_text
    except Exception as exc:
        logger.warning("Using deterministic alert fallback due to Gemini error: %s", exc)
        return fallback_text