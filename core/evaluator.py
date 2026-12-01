from datetime import datetime, timedelta, timezone
from typing import Any
from core.database import get_all_state


def _is_on_cooldown(rule: dict[str, Any], now: datetime) -> bool:
    snoozed_until = rule.get("snoozed_until")
    if snoozed_until:
        snooze_dt = datetime.fromisoformat(snoozed_until)
        if snooze_dt.tzinfo is None:
            snooze_dt = snooze_dt.replace(tzinfo=timezone.utc)
        if now < snooze_dt:
            return True

    last_triggered = rule.get("last_triggered") or rule.get("last_triggered_at")
    if last_triggered:
        last_dt = datetime.fromisoformat(last_triggered)
        if last_dt.tzinfo is None:
            last_dt = last_dt.replace(tzinfo=timezone.utc)
        if now < last_dt + timedelta(hours=rule.get("cooldown_hours", 48)):
            return True

    return False


def _get_forecast_temps(forecast: dict[str, Any]) -> tuple[float | None, float | None]:
    """Safely extracts (current_temp, min_48h_temp) regardless of exact key naming."""
    if not forecast:
        return None, None

    current_t = next(
        (
            forecast[k]
            for k in ("current_temp_c", "current_temp", "temp_now_c", "temperature_c")
            if k in forecast and forecast[k] is not None
        ),
        None,
    )
    min_48h = next(
        (
            forecast[k]
            for k in ("min_temp_48h_c", "min_48h_c", "min_temp_c", "min_temp_next_48h_c")
            if k in forecast and forecast[k] is not None
        ),
        None,
    )

    # If forecast only provides an hourly temperature list, compute the minimum directly
    if min_48h is None and isinstance(forecast.get("hourly_temps_c"), list) and forecast["hourly_temps_c"]:
        min_48h = min(forecast["hourly_temps_c"])

    return current_t, min_48h


def evaluate_rules(forecast: dict[str, Any]) -> list[dict[str, Any]]:
    """
    Deterministic rule engine. Checks tracked items, weather forecasts, and scheduled clocks
    against active watch rules without calling any LLM.
    """
    state = get_all_state()
    now = datetime.now(timezone.utc)
    items_by_name = {item["name"]: item for item in state["items"]}
    triggered = []

    for rule in state["rules"]:
        if not rule.get("active") or _is_on_cooldown(rule, now):
            continue

        cond = rule["condition"]
        rtype = rule["trigger_type"]

        # RULE TYPE 1: One-off date/time reminder (e.g., "remember gift on Friday")
        if rtype == "scheduled_time":
            remind_at = datetime.fromisoformat(cond["remind_at"])
            if remind_at.tzinfo is None:
                remind_at = remind_at.replace(tzinfo=timezone.utc)
            if now >= remind_at:
                triggered.append({
                    "rule": rule,
                    "item": {"name": rule["item_name"]},
                    "reason": cond.get("message", rule["name"]),
                })
            continue

        # Condition rules below require a matching tracked_item
        item = items_by_name.get(rule["item_name"])
        if not item:
            continue

        attrs = item["attributes"]

        # RULE TYPE 2: Mileage interval
        if rtype == "mileage_interval":
            odo = attrs.get("odometer_km")
            last_oil = attrs.get("last_oil_change_km")
            if odo is None or last_oil is None:
                continue

            driven = odo - last_oil
            threshold = cond["interval_km"] - cond.get("warn_before_km", 0)
            if driven >= threshold:
                remaining = max(0, cond["interval_km"] - driven)
                triggered.append({
                    "rule": rule,
                    "item": item,
                    "reason": (
                        f"Driven {driven:,} km since last oil change "
                        f"({remaining:,} km remaining before {cond['interval_km']:,} km interval)."
                    ),
                })

        # RULE TYPE 3: Weather window (e.g., pre-freeze car wash)
        elif rtype == "weather_window":
            current_t, min_48h = _get_forecast_temps(forecast)
            if current_t is None or min_48h is None:
                continue

            last_wash = attrs.get("last_wash_date")
            if last_wash:
                days_since_wash = (now.date() - datetime.fromisoformat(last_wash).date()).days
                if days_since_wash < 5:
                    continue

            if current_t >= cond["min_temp_now_c"] and min_48h <= cond["forecast_drop_below_c"]:
                triggered.append({
                    "rule": rule,
                    "item": item,
                    "reason": (
                        f"Current temp is {current_t}°C (above freezing), but forecast drops to "
                        f"{min_48h}°C within 48h—good window to wash before doors/seals freeze."
                    ),
                })

    return triggered