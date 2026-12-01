# Proactive Personal Assistant (Telegram + Gemini + SQLite)

A proactive, zero-friction personal assistant built in Python. Instead of acting purely as a reactive chatbot, it tracks real-world context (vehicle mileage, local 48-hour weather windows, and natural-language reminders) in SQLite and reaches out via Telegram only when an actionable condition or scheduled time is met.

## Architecture

The codebase separates core business logic from external messaging interfaces:

```text
HelperBot/
├── core/
│   ├── database.py       # SQLite persistence (tracked items, watch rules, GPS location, chat_id)
│   ├── weather.py        # Async 48h forecast client via Open-Meteo (no API key required)
│   ├── evaluator.py      # Deterministic rule engine (zero LLM cost on background polling)
│   └── agent.py          # Gemini tool-calling interface (natural language -> structured rules)
├── adapters/
│   └── telegram_bot.py   # Telegram polling, /start location button, inline Snooze/Done actions
└── tests/
    └── test_evaluator.py # Pytest suite covering mileage, weather, scheduled clocks, and location
```

### Key Design Decisions
- **Deterministic Background Polling:** A background job evaluates watch rules every 30 seconds against SQLite state, local time (`Europe/Helsinki`), and Open-Meteo forecasts without invoking an LLM until a rule actually triggers.
- **Natural-Language Rule Creation:** Texting *"Remember gift on Friday"*, *"My odometer is now 144,200 km"*, or *"Remind me to bring plants inside if temp drops below 2C"* uses Gemini function calling to update SQLite state automatically.
- **Native Telegram Location Sync:** Tapping **📍 Share My Location** after `/start` (or sending any Telegram location pin) saves your coordinates to SQLite so weather rules follow your current location without editing config files.
- **Actionable Inline Alerts:** Notifications include **Done** and **Snooze 48h** buttons, while one-off `scheduled_time` reminders automatically deactivate after firing once.

---

## Quickstart

### 1. Prerequisites
- Python 3.11+
- [`uv`](https://docs.astral.sh/uv/) package manager
- A Telegram Bot Token from [@BotFather](https://t.me/BotFather)
- A Gemini API key from [Google AI Studio](https://aistudio.google.com/)

### 2. Install Dependencies
```bash
uv sync
```

### 3. Configure Environment
Create a `.env` file in the project root:
```env
TELEGRAM_BOT_TOKEN=your_telegram_bot_token
GEMINI_API_KEY=your_gemini_api_key
```

### 4. Run Tests & Start the Bot
```bash
# Run the unit test suite
uv run pytest -v

# Start the Telegram bot
uv run python -m adapters.telegram_bot
```

---

## Usage Examples in Telegram

| Command / Message | What Happens |
| :--- | :--- |
| `/start` | Connects your chat and displays a one-tap **📍 Share My Location** button |
| `/status` | Shows your saved GPS coordinates, tracked items, and active rule count |
| `/check` | Runs an immediate evaluation of all active rules |
| *"Remember gift on Friday"* | Schedules a one-off `Europe/Helsinki` reminder and deactivates after alerting |
| *"My odometer is now 144,200 km"* | Updates vehicle mileage and alerts when approaching the oil-change interval |
| *"How is the weather looking?"* | Replies using the live 48-hour forecast for your saved Telegram location |