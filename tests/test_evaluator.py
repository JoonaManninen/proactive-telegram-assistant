from datetime import datetime, timedelta, timezone
import pytest

import core.database as db
from core.evaluator import evaluate_rules


@pytest.fixture(autouse=True)
def isolated_db(tmp_path, monkeypatch):
    """Redirects SQLite to a clean temporary database so real assistant.db and seeded rows don't interfere."""
    test_db_path = tmp_path / "test_assistant.db"
    monkeypatch.setattr(db, "DB_PATH", test_db_path)
    db.init_db()
    with db.get_conn() as conn:
        conn.execute("DELETE FROM watch_rules")
        conn.execute("DELETE FROM tracked_items")
    yield test_db_path


def test_mileage_interval_triggers_within_warning_window():
    db.upsert_item("My Car", "vehicle", {"odometer_km": 144200, "last_oil_change_km": 130000})
    db.upsert_rule(
        "Oil Change",
        "My Car",
        "mileage_interval",
        {"interval_km": 15000, "warn_before_km": 1000},
    )

    alerts = evaluate_rules({"current_temp_c": 5.0, "min_temp_48h_c": 1.0})
    assert len(alerts) == 1
    assert alerts[0]["rule"]["name"] == "Oil Change"
    assert "14,200 km" in alerts[0]["reason"]


def test_mileage_interval_stays_silent_when_far_from_limit():
    db.upsert_item("My Car", "vehicle", {"odometer_km": 135000, "last_oil_change_km": 130000})
    db.upsert_rule(
        "Oil Change",
        "My Car",
        "mileage_interval",
        {"interval_km": 15000, "warn_before_km": 1000},
    )

    alerts = evaluate_rules({"current_temp_c": 5.0, "min_temp_48h_c": 1.0})
    assert alerts == []


def test_weather_window_triggers_before_freeze():
    db.upsert_item("My Car", "vehicle", {"odometer_km": 135000})
    db.upsert_rule(
        "Pre-Freeze Car Wash",
        "My Car",
        "weather_window",
        {"min_temp_now_c": 1.0, "forecast_drop_below_c": -3.0, "hours_ahead": 48},
    )

    alerts = evaluate_rules({"current_temp_c": 2.5, "min_temp_48h_c": -5.0})
    assert len(alerts) == 1
    assert alerts[0]["rule"]["name"] == "Pre-Freeze Car Wash"


def test_weather_window_skips_if_washed_recently():
    yesterday = (datetime.now(timezone.utc) - timedelta(days=1)).date().isoformat()
    db.upsert_item("My Car", "vehicle", {"last_wash_date": yesterday})
    db.upsert_rule(
        "Pre-Freeze Car Wash",
        "My Car",
        "weather_window",
        {"min_temp_now_c": 1.0, "forecast_drop_below_c": -3.0, "hours_ahead": 48},
    )

    alerts = evaluate_rules({"current_temp_c": 2.5, "min_temp_48h_c": -5.0})
    assert alerts == []


def test_scheduled_time_silent_before_due_and_triggers_when_due():
    future_time = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
    db.upsert_rule(
        "Buy Gift",
        "General",
        "scheduled_time",
        {"remind_at": future_time, "message": "Buy birthday gift on Friday"},
    )

    # Should not trigger yet
    assert evaluate_rules({}) == []

    # Update rule to a timestamp in the past so it is due now
    past_time = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
    db.upsert_rule(
        "Buy Gift",
        "General",
        "scheduled_time",
        {"remind_at": past_time, "message": "Buy birthday gift on Friday"},
    )

    alerts = evaluate_rules({})
    assert len(alerts) == 1
    assert alerts[0]["reason"] == "Buy birthday gift on Friday"

    # Deactivating turns off the one-off reminder permanently
    rule_id = alerts[0]["rule"]["id"]
    db.deactivate_rule(rule_id)
    assert evaluate_rules({}) == []


def test_snooze_suppresses_triggered_rule():
    past_time = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
    db.upsert_rule(
        "Call Dentist",
        "General",
        "scheduled_time",
        {"remind_at": past_time, "message": "Call dentist"},
    )

    rule_id = db.get_all_state()["rules"][0]["id"]
    db.snooze_rule(rule_id, hours=48)
    assert evaluate_rules({}) == []


def test_save_and_get_location(monkeypatch):
    monkeypatch.delenv("LATITUDE", raising=False)
    monkeypatch.delenv("LONGITUDE", raising=False)

    # Defaults to Helsinki before any Telegram pin is shared
    assert db.get_location() == (60.1699, 24.9384)

    # Updates after sharing a Telegram location pin (e.g., Kemiö)
    db.save_location(60.1636, 22.7286)
    assert db.get_location() == (60.1636, 22.7286)