import json
import logging
import os
from datetime import datetime, timezone
from typing import Any
from google import genai
from google.genai import types
from core.database import get_all_state, upsert_item, upsert_rule

logger = logging.getLogger("agent")
_ORDERED_MODELS: list[str] | None = None


def _get_client() -> genai.Client:
    """Creates the Gemini client using v1beta API and a 15-second timeout."""
    return genai.Client(
        api_key=os.environ["GEMINI_API_KEY"],
        http_options=types.HttpOptions(
            api_version="v1beta",
            timeout=15_000,
            retry_options=types.HttpRetryOptions(attempts=1),  # Fail fast so fallback runs immediately
        ),
    )


def _get_candidate_models(client: genai.Client) -> list[str]:
    """
    Queries Google's API once at startup to find which Gemini Flash models
    your API key can access, ordered from newest to oldest.
    """
    global _ORDERED_MODELS
    if _ORDERED_MODELS:
        return _ORDERED_MODELS

    available = []
    for m in client.models.list():
        actions = getattr(m, "supported_actions", []) or []
        if "generateContent" in actions and "gemini" in m.name and "flash" in m.name:
            name = m.name.replace("models/", "")
            if "image" not in name and "audio" not in name and "tts" not in name:
                available.append(name)

    preferred_order = [
        "gemini-3.8-flash",
        "gemini-3-flash-preview",
        "gemini-2.5-flash",
        "gemini-2.0-flash",
        "gemini-2.5-flash-lite",
    ]
    ordered = [m for m in preferred_order if m in available]
    for m in available:
        if m not in ordered:
            ordered.append(m)

    if not ordered:
        raise RuntimeError("No Gemini Flash models with generateContent found on this API key.")

    logger.info(f"Model fallback chain: {ordered}")
    _ORDERED_MODELS = ordered
    return _ORDERED_MODELS


# --- TOOLS GIVEN TO GEMINI ---
# Gemini reads the function names, type hints, and docstrings below to decide
# when and how to call them when you send a chat message.

def update_item_attributes(item_name: str, category: str, attributes_json: str) -> str:
    """Create or update attributes on a tracked item (e.g., odometer_km, last_wash_date, last_oil_change_km)."""
    patch = json.loads(attributes_json)
    result = upsert_item(item_name, category, patch)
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
    trigger_type must be 'mileage_interval' or 'weather_window'.
    For 'mileage_interval', condition_json needs: {"interval_km": int, "warn_before_km": int}.
    For 'weather_window', condition_json needs: {"min_temp_now_c": float, "forecast_drop_below_c": float, "hours_ahead": 48}.
    """
    cond = json.loads(condition_json)
    result = upsert_rule(rule_name, item_name, trigger_type, cond, cooldown_hours, active)
    return json.dumps(result)


def chat_with_assistant(user_message: str, weather_summary: dict[str, Any]) -> str:
    """
    Handles conversational messages:
    1. Injects your current SQLite state + live weather into the prompt.
    2. Lets Gemini automatically call `update_item_attributes` or `save_watch_rule`.
    3. Falls back to the next Flash model if one returns a 503 high-demand error.
    """
    client = _get_client()
    models = _get_candidate_models(client)
    current_state = get_all_state()
    today_str = datetime.now(timezone.utc).date().isoformat()

    system_prompt = (
        "You are a proactive personal assistant running on the user's phone. "
        "You track items (such as the user's car, plants, or home maintenance) and watch rules. "
        "When the user tells you an update (e.g. 'I washed the car today', 'Odometer is 143,200 km', "
        "or 'Remind me to bring plants inside if temp drops below 2C'), call the appropriate tool "
        "to update the database, then confirm concisely. "
        f"Today's date is {today_str}."
    )

    context_message = f"""Current Database State:
{json.dumps(current_state, indent=2)}

Current Weather Summary: Current {weather_summary['current_temp_c']}°C, 48h Min {weather_summary['min_temp_next_48h_c']}°C, Max {weather_summary['max_temp_next_48h_c']}°C.

User Message: {user_message}"""

    last_err = None
    for model_id in models:
        try:
            logger.info(f"Trying model: {model_id}")
            chat = client.chats.create(
                model=model_id,
                config=types.GenerateContentConfig(
                    system_instruction=system_prompt,
                    tools=[update_item_attributes, save_watch_rule],
                    temperature=0.2,
                ),
            )
            response = chat.send_message(context_message)
            return response.text or "Updated."
        except Exception as exc:
            logger.warning(f"Model {model_id} unavailable ({exc}), trying next...")
            last_err = exc

    return f"All Gemini models are temporarily busy ({last_err}). Please try again in a moment."


def format_proactive_alert(triggered_item: dict[str, Any]) -> str:
    """Turns a raw rule trigger dict into a natural 2-sentence push notification."""
    client = _get_client()
    models = _get_candidate_models(client)
    prompt = f"""Write a short, friendly, actionable phone notification (2-3 sentences max) based on this triggered alert:
{json.dumps(triggered_item, indent=2)}"""

    for model_id in models:
        try:
            response = client.models.generate_content(model=model_id, contents=prompt)
            if response.text:
                return response.text
        except Exception as exc:
            logger.warning(f"Alert formatting failed on {model_id}: {exc}")
            continue

    # Fallback: if Gemini is overloaded, still send the plain-text rule reason
    rule_name = triggered_item["rule"]["name"]
    return f"{rule_name}: {triggered_item['reason']}"