from datetime import datetime, timedelta, timezone
from typing import Any
from core.database import get_all_state


def _is_on_cooldown(rule: dict[str, Any], now: datetime) -> bool:
    """Returns True if the rule was recently triggered or snoozed (prevents duplicate alerts)."""
    if rule["snoozed_until"]:
        if now < datetime.fromisoformat(rule["snoozed_until"]):
            return True
    if rule["last_triggered_at"]:
        last = datetime.fromisoformat(rule["last_triggered_at"])
        if now < last + timedelta(hours=rule["cooldown_hours"]):
            return True
    return False


def evaluate_rules(forecast: dict[str, Any]) -> list[dict[str, Any]]:
    """
    Checks all active rules against your saved items and the weather forecast.
    Pure Python logic—runs locally with zero AI cost and zero hallucinations.
    """
    now = datetime.now(timezone.utc)
    state = get_all_state()
    items_by_name = {item["name"]: item for item in state["items"]}
    triggered: list[dict[str, Any]] = []

    for rule in state["rules"]:
        # Skip disabled rules or rules still in their cooldown/snooze period
        if not rule["active"] or _is_on_cooldown(rule, now):
            continue

        # Find the item this rule belongs to (e.g., "My Car")
        item = items_by_name.get(rule["item_name"])
        if not item:
            continue

        attrs = item["attributes"]
        cond = rule["condition"]
        rtype = rule["trigger_type"]

        # RULE TYPE 1: Check if mileage is close to the service interval
        if rtype == "mileage_interval":
            odo = attrs.get("odometer_km", 0)
            last_service = attrs.get("last_oil_change_km", 0)
            interval = cond.get("interval_km", 15000)
            warn_before = cond.get("warn_before_km", 1000)

            km_since = odo - last_service
            km_remaining = interval - km_since

            if km_remaining <= warn_before:
                triggered.append({
                    "rule": rule,
                    "item": item,
                    "reason": f"{km_since} km driven since last service ({km_remaining} km remaining before {interval} km limit).",
                })

        # RULE TYPE 2: Check if it's warm enough to act now before a freeze hits
        elif rtype == "weather_window":
            current_temp = forecast["current_temp_c"]
            min_future = forecast["min_temp_next_48h_c"]
            min_now = cond.get("min_temp_now_c", 1.0)
            drop_below = cond.get("forecast_drop_below_c", -3.0)

            # Optional check: only remind to wash if enough days passed since last wash
            days_ok = True
            if "min_days_since_wash" in cond and "last_wash_date" in attrs:
                last_wash = datetime.fromisoformat(attrs["last_wash_date"]).date()
                days_since = (now.date() - last_wash).days
                days_ok = days_since >= cond["min_days_since_wash"]

            if current_temp >= min_now and min_future <= drop_below and days_ok:
                triggered.append({
                    "rule": rule,
                    "item": item,
                    "reason": (
                        f"Currently {current_temp}°C (good window to act), "
                        f"dropping to {min_future}°C within the next 48 hours."
                    ),
                })

    return triggered