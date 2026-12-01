import json
import os
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

# Path where the SQLite database file will be saved (in the root project folder)
DB_PATH = Path(__file__).resolve().parent.parent / "assistant.db"


def get_conn() -> sqlite3.Connection:
    """Opens a connection to SQLite and lets us access columns by name (e.g., row['name'])."""
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    """Creates the 3 database tables if they don't exist yet, and adds starter demo data."""
    with get_conn() as conn:
        conn.executescript("""
            -- Stores things you own/track (e.g., "My Car", "Balcony Plants")
            CREATE TABLE IF NOT EXISTS tracked_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT UNIQUE NOT NULL,
                category TEXT NOT NULL,
                attributes_json TEXT NOT NULL,  -- Flexible JSON dictionary of stats/dates
                updated_at TEXT NOT NULL
            );

            -- Stores conditions the background checker watches for
            CREATE TABLE IF NOT EXISTS watch_rules (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT UNIQUE NOT NULL,
                item_name TEXT NOT NULL,
                trigger_type TEXT NOT NULL,     -- e.g., 'mileage_interval' or 'weather_window'
                condition_json TEXT NOT NULL,   -- Thresholds stored as JSON
                cooldown_hours INTEGER NOT NULL DEFAULT 48,
                snoozed_until TEXT,
                last_triggered_at TEXT,
                active INTEGER NOT NULL DEFAULT 1
            );

            -- Key-value store for app settings (like your Telegram chat_id)
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
        """)

        # If the database is brand new (0 items), insert sample car data and 2 rules
        existing = conn.execute("SELECT COUNT(*) FROM tracked_items").fetchone()[0]
        if existing == 0:
            now = datetime.now(timezone.utc).isoformat()
            conn.execute(
                "INSERT INTO tracked_items (name, category, attributes_json, updated_at) VALUES (?, ?, ?, ?)",
                (
                    "My Car",
                    "vehicle",
                    json.dumps({
                        "odometer_km": 142500,
                        "daily_avg_km": 45,
                        "last_oil_change_km": 128200,
                        "last_wash_date": "2026-11-10",
                    }),
                    now,
                ),
            )
            conn.execute(
                """INSERT INTO watch_rules (name, item_name, trigger_type, condition_json, cooldown_hours)
                   VALUES (?, ?, ?, ?, ?)""",
                (
                    "Oil Change Reminder",
                    "My Car",
                    "mileage_interval",
                    json.dumps({"interval_km": 15000, "warn_before_km": 1000}),
                    72,
                ),
            )
            conn.execute(
                """INSERT INTO watch_rules (name, item_name, trigger_type, condition_json, cooldown_hours)
                   VALUES (?, ?, ?, ?, ?)""",
                (
                    "Pre-Freeze Car Wash",
                    "My Car",
                    "weather_window",
                    json.dumps({
                        "min_temp_now_c": 1.0,
                        "forecast_drop_below_c": -3.0,
                        "hours_ahead": 48,
                        "min_days_since_wash": 14,
                    }),
                    48,
                ),
            )


def save_chat_id(chat_id: int) -> None:
    """Remembers your Telegram chat ID so the bot can message you proactively later."""
    with get_conn() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO settings (key, value) VALUES ('telegram_chat_id', ?)",
            (str(chat_id),),
        )


def get_chat_id() -> int | None:
    """Retrieves your saved Telegram chat ID (returns None if you haven't messaged the bot yet)."""
    with get_conn() as conn:
        row = conn.execute(
            "SELECT value FROM settings WHERE key = 'telegram_chat_id'"
        ).fetchone()
    return int(row["value"]) if row else None

def save_location(lat: float, lon: float) -> None:
    """Saves your latest GPS coordinates from Telegram into SQLite."""
    with get_conn() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO settings (key, value) VALUES ('latitude', ?)",
            (str(lat),),
        )
        conn.execute(
            "INSERT OR REPLACE INTO settings (key, value) VALUES ('longitude', ?)",
            (str(lon),),
        )

def get_location() -> tuple[float, float]:
    """
    Returns saved (lat, lon) from SQLite if you shared your location in Telegram,
    otherwise falls back to .env or Helsinki defaults.
    """
    with get_conn() as conn:
        lat_row = conn.execute("SELECT value FROM settings WHERE key = 'latitude'").fetchone()
        lon_row = conn.execute("SELECT value FROM settings WHERE key = 'longitude'").fetchone()

    lat = float(lat_row["value"]) if lat_row else float(os.getenv("LATITUDE", "60.1699"))
    lon = float(lon_row["value"]) if lon_row else float(os.getenv("LONGITUDE", "24.9384"))
    return lat, lon

def get_all_state() -> dict[str, Any]:
    """Reads all tracked items and watch rules from SQLite and parses their JSON fields."""
    with get_conn() as conn:
        items = [
            {
                "name": r["name"],
                "category": r["category"],
                "attributes": json.loads(r["attributes_json"]),
                "updated_at": r["updated_at"],
            }
            for r in conn.execute("SELECT * FROM tracked_items").fetchall()
        ]
        rules = [
            {
                "id": r["id"],
                "name": r["name"],
                "item_name": r["item_name"],
                "trigger_type": r["trigger_type"],
                "condition": json.loads(r["condition_json"]),
                "cooldown_hours": r["cooldown_hours"],
                "snoozed_until": r["snoozed_until"],
                "last_triggered_at": r["last_triggered_at"],
                "active": bool(r["active"]),
            }
            for r in conn.execute("SELECT * FROM watch_rules").fetchall()
        ]
    return {"items": items, "rules": rules}


def upsert_item(name: str, category: str, attributes_patch: dict[str, Any]) -> dict[str, Any]:
    """
    'Upsert' = Update if it exists, Insert if it doesn't.
    Merges new attributes (e.g., new odometer) into existing ones without erasing old fields.
    """
    now = datetime.now(timezone.utc).isoformat()
    with get_conn() as conn:
        row = conn.execute(
            "SELECT category, attributes_json FROM tracked_items WHERE name = ?", (name,)
        ).fetchone()
        if row:
            # Merge old dictionary + new dictionary
            merged = {**json.loads(row["attributes_json"]), **attributes_patch}
            conn.execute(
                "UPDATE tracked_items SET attributes_json = ?, updated_at = ? WHERE name = ?",
                (json.dumps(merged), now, name),
            )
        else:
            merged = attributes_patch
            conn.execute(
                "INSERT INTO tracked_items (name, category, attributes_json, updated_at) VALUES (?, ?, ?, ?)",
                (name, category, json.dumps(merged), now),
            )
    return {"name": name, "attributes": merged}


def upsert_rule(
    name: str,
    item_name: str,
    trigger_type: str,
    condition: dict[str, Any],
    cooldown_hours: int = 48,
    active: bool = True,
) -> dict[str, Any]:
    """Creates a new watch rule, or overwrites it if a rule with the same name already exists."""
    with get_conn() as conn:
        conn.execute(
            """INSERT INTO watch_rules (name, item_name, trigger_type, condition_json, cooldown_hours, active)
               VALUES (?, ?, ?, ?, ?, ?)
               ON CONFLICT(name) DO UPDATE SET
                   item_name = excluded.item_name,
                   trigger_type = excluded.trigger_type,
                   condition_json = excluded.condition_json,
                   cooldown_hours = excluded.cooldown_hours,
                   active = excluded.active""",
            (name, item_name, trigger_type, json.dumps(condition), cooldown_hours, int(active)),
        )
    return {"status": "saved", "rule": name, "condition": condition}


def mark_rule_triggered(rule_id: int) -> None:
    """Records the timestamp when an alert was sent so we don't spam you every check."""
    now = datetime.now(timezone.utc).isoformat()
    with get_conn() as conn:
        conn.execute(
            "UPDATE watch_rules SET last_triggered_at = ? WHERE id = ?", (now, rule_id)
        )


def snooze_rule(rule_id: int, hours: int = 48) -> None:
    """Pauses a rule until X hours from now (triggered when you tap 'Snooze' in Telegram)."""
    until = (datetime.now(timezone.utc) + timedelta(hours=hours)).isoformat()
    with get_conn() as conn:
        conn.execute(
            "UPDATE watch_rules SET snoozed_until = ? WHERE id = ?", (until, rule_id)
        )

def deactivate_rule(rule_id: int) -> None:
    """Turns off a one-time reminder after it fires so it doesn't repeat."""
    with get_conn() as conn:
        conn.execute("UPDATE watch_rules SET active = 0 WHERE id = ?", (rule_id,))