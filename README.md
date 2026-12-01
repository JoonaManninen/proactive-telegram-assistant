# Proactive Personal Assistant (Telegram + Gemini)

A stateful, proactive personal assistant that tracks personal assets, maintenance intervals, and local weather windows—sending actionable Telegram notifications with interactive buttons before deadlines or weather shifts hit.

Built with a decoupled architecture separating deterministic rule evaluation and SQLite persistence (`core/`) from the messaging interface (`adapters/`).

---

## Key Features

- **Natural-Language Memory & Rule Creation:** Send plain-English updates (e.g., *"My odometer is now 144,200 km"* or *"Remind me to bring balcony plants inside if temp drops below 2°C"*). Gemini parses the intent via Automatic Function Calling (AFC) and persists structured attributes and watch rules to SQLite.
- **Deterministic Rule Engine:** Evaluates mileage intervals and 48-hour weather windows locally in Python—eliminating LLM token costs and hallucination risks during background checks.
- **Proactive Background Monitoring:** Uses `python-telegram-bot`'s `JobQueue` (APScheduler) to evaluate active rules on a schedule or on demand via `/check`.
- **Interactive Notification Actions:** Push notifications include inline **Done** (updates item state and applies a cooldown) and **Snooze 48h** buttons.
- **API Resilience & Non-Blocking Concurrency:** Dynamically discovers available Gemini Flash models on `v1beta` with automatic fallback on `503` high-demand spikes, graceful plain-text alert degradation, and `asyncio.to_thread` offloading so the Telegram event loop never blocks.

---

## Architecture

The codebase is split into two independent layers:

### `core/` (Domain Logic & Persistence — Interface-Agnostic)
- **`core/database.py`**: SQLite schema (`tracked_items`, `watch_rules`, `settings`), JSON attribute merging (`upsert_item`), cooldown/snooze timestamps, and starter data seeding.
- **`core/weather.py`**: Async HTTP client (`httpx`) querying the Open-Meteo Forecast API for current conditions and 48-hour min/max temperatures (defaults to Helsinki, Finland: `60.1699, 24.9384`).
- **`core/evaluator.py`**: Pure-Python rule engine evaluating `mileage_interval` and `weather_window` triggers while enforcing cooldown and snooze windows.
- **`core/agent.py`**: `google-genai` integration exposing `update_item_attributes` and `save_watch_rule` tools to Gemini Flash, complete with model discovery and fallback handling.

### `adapters/` (Delivery Channel)
- **`adapters/telegram_bot.py`**: Telegram command handlers (`/start`, `/status`, `/check`), free-text chat routing, inline keyboard callback handlers, and recurring background job scheduling.

### `tests/` (Automated Verification)
- **`tests/test_evaluator.py`**: Isolated `pytest` suite verifying mileage thresholds, pre-freeze weather windows, wash-recency guards, and cooldown suppression against temporary SQLite databases.

---

## Tech Stack

- **Language & Package Manager:** Python 3.11+, `uv`
- **LLM & Tool Calling:** `google-genai` (Gemini Flash, `v1beta` AFC)
- **Messaging & Scheduling:** `python-telegram-bot[job-queue]`
- **Weather Data:** Open-Meteo REST API (`httpx`)
- **Database:** SQLite (`sqlite3`)
- **Testing:** `pytest`

---

## Quickstart

### 1. Prerequisites
- Python 3.11 or newer
- [`uv`](https://docs.astral.sh/uv/) installed
- A Gemini API key from [Google AI Studio](https://aistudio.google.com/)
- A Telegram bot token from [`@BotFather`](https://t.me/BotFather)

### 2. Install Dependencies
```bash
uv sync
```

### 3. Configure Environment Variables
Create a `.env` file from the provided template and add your own API keys:
```bash
cp .env.example .env
```

| Variable | Description |
| :--- | :--- |
| `GEMINI_API_KEY` | Your Google AI Studio API key |
| `TELEGRAM_BOT_TOKEN` | Bot token generated via `@BotFather` |
| `LATITUDE` / `LONGITUDE` | Location for Open-Meteo forecasts (defaults to `60.1699`, `24.9384` — Helsinki, Finland) |

### 4. Run the Test Suite
```bash
uv run pytest -v
```

### 5. Start the Bot
```bash
uv run python -m adapters.telegram_bot
```
Open your bot in Telegram and send `/start` to register your chat ID.

---

## Example Commands & Prompts

| Input | Behavior |
| :--- | :--- |
| `/start` | Registers your Telegram `chat_id` for proactive push alerts |
| `/status` | Displays all currently tracked items and active rule counts |
| `/check` | Immediately runs the weather fetch and rule evaluator |
| *"My odometer is 144,300 km"* | Updates `odometer_km` on `My Car` via Gemini tool calling |
| *"I washed the car today"* | Updates `last_wash_date` to today's ISO date |
| *"Alert me to cover outdoor plants if it drops below 0°C"* | Creates a new `weather_window` watch rule in SQLite |

---

## Future Improvements

- Add `scheduled_time` one-off alarms (e.g., *"Remind me tomorrow at 9:00"*).
- Expose item/rule deletion tools and a `/rules` inspection command in Telegram.
- Add optional Google Calendar API integration for syncing time-bound reminders to mobile calendars.