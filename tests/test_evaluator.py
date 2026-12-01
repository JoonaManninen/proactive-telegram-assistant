from datetime import datetime, timedelta, timezone
from pathlib import Path
import pytest

import core.database as db
from core.evaluator import evaluate_rules


@pytest.fixture
def isolated_db(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    """
    Redirects DB_PATH to a fresh temporary SQLite file for each test
    so unit tests never touch or overwrite your real assistant.db.
    """
    test_db_path = tmp_path / "test_assistant.db"
    monkeypatch.setattr(db, "DB_PATH", test_db_path)
    db.init_db()
    return test_db_path


def test_mileage_interval_triggers_within_warn_window(isolated_db: Path):
    """Rule should fire when remaining km is at or below warn_before_km."""
    # Pre-seeded car: last_oil_change_km = 128200, interval = 15000, warn_before = 1000
    # 142500 - 128200 = 14300 km driven -> 700 km remaining (<= 1000 warn window)
    neutral_forecast = {
        "current_temp_c": -5.0,
        "min_temp_next_48h_c": -8.0,
        "max_temp_next_48h_c": -2.0,
    }

    triggered = evaluate_rules(neutral_forecast)
    rule_names = [t["rule"]["name"] for t in triggered]

    assert "Oil Change Reminder" in rule_names
    assert "700 km remaining" in triggered[0]["reason"]


def test_mileage_interval_does_not_trigger_when_plenty_of_km_left(isolated_db: Path):
    """Rule should stay silent right after a fresh oil change."""
    db.upsert_item("My Car", "vehicle", {"odometer_km": 143000, "last_oil_change_km": 142800})
    neutral_forecast = {
        "current_temp_c": -5.0,
        "min_temp_next_48h_c": -8.0,
        "max_temp_next_48h_c": -2.0,
    }

    triggered = evaluate_rules(neutral_forecast)
    rule_names = [t["rule"]["name"] for t in triggered]

    assert "Oil Change Reminder" not in rule_names


def test_weather_window_triggers_before_freeze(isolated_db: Path):
    """Pre-freeze car wash rule fires when temp is >= 1C now and drops <= -3C within 48h."""
    # Push oil change out so only the weather rule fires
    db.upsert_item(
        "My Car",
        "vehicle",
        {
            "odometer_km": 143000,
            "last_oil_change_km": 142800,
            "last_wash_date": (datetime.now(timezone.utc).date() - timedelta(days=20)).isoformat(),
        },
    )
    forecast = {
        "current_temp_c": 2.5,
        "min_temp_next_48h_c": -4.5,
        "max_temp_next_48h_c": 3.0,
    }

    triggered = evaluate_rules(forecast)
    assert len(triggered) == 1
    assert triggered[0]["rule"]["name"] == "Pre-Freeze Car Wash"
    assert "2.5°C" in triggered[0]["reason"]


def test_weather_window_skips_if_washed_recently(isolated_db: Path):
    """Rule should not fire if min_days_since_wash (14 days) has not elapsed."""
    db.upsert_item(
        "My Car",
        "vehicle",
        {
            "odometer_km": 143000,
            "last_oil_change_km": 142800,
            "last_wash_date": (datetime.now(timezone.utc).date() - timedelta(days=3)).isoformat(),
        },
    )
    forecast = {
        "current_temp_c": 2.5,
        "min_temp_next_48h_c": -4.5,
        "max_temp_next_48h_c": 3.0,
    }

    triggered = evaluate_rules(forecast)
    assert triggered == []


def test_cooldown_and_snooze_suppress_alerts(isolated_db: Path):
    """Marking a rule triggered or snoozed should prevent duplicate alerts during the window."""
    forecast = {
        "current_temp_c": 2.5,
        "min_temp_next_48h_c": -4.5,
        "max_temp_next_48h_c": 3.0,
    }

    # First run triggers rules
    initial = evaluate_rules(forecast)
    assert len(initial) >= 1

    # Mark every triggered rule as triggered/snoozed
    for alert in initial:
        db.mark_rule_triggered(alert["rule"]["id"])
        db.snooze_rule(alert["rule"]["id"], hours=48)

    # Immediate second evaluation must return zero alerts
    assert evaluate_rules(forecast) == []