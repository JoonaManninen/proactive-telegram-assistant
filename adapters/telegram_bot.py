import asyncio
import logging
import os
from datetime import datetime, timezone
from dotenv import load_dotenv
from telegram import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    ReplyKeyboardMarkup,
    ReplyKeyboardRemove,
    Update,
)
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from core.agent import chat_with_assistant, format_proactive_alert
from core.database import (
    deactivate_rule,
    get_all_state,
    get_chat_id,
    get_location,
    init_db,
    mark_rule_triggered,
    save_chat_id,
    save_location,
    snooze_rule,
    upsert_item,
)
from core.evaluator import evaluate_rules
from core.weather import get_48h_forecast

load_dotenv()
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("telegram-adapter")


async def start_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Saves chat_id and offers a one-tap button to share your current location."""
    save_chat_id(update.effective_chat.id)

    location_keyboard = ReplyKeyboardMarkup(
        [[KeyboardButton("📍 Share My Location", request_location=True)]],
        resize_keyboard=True,
        one_time_keyboard=True,
    )

    await update.message.reply_text(
        "Proactive Assistant connected! I'm tracking your car's oil interval, reminders, and local weather windows.\n\n"
        "Tap '📍 Share My Location' below so weather forecasts match where you are, or try telling me:\n"
        "• 'My odometer is now 144,200 km'\n"
        "• 'Remember gift on Friday'\n"
        "• 'Remind me to bring balcony plants inside if temp drops below 2C'\n"
        "• Send /check to run a proactive check right now.",
        reply_markup=location_keyboard,
    )


async def status_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Displays your saved coordinates, tracked items, and active rule count."""
    state = get_all_state()
    lat, lon = get_location()
    await update.message.reply_text(
        f"Saved Location: {lat:.4f}, {lon:.4f}\n\n"
        f"Tracked Items:\n{state['items']}\n\n"
        f"Active Rules: {len(state['rules'])}"
    )


async def run_proactive_check(context: ContextTypes.DEFAULT_TYPE) -> None:
    """Evaluates all active rules against current weather/clock and sends Telegram alerts."""
    chat_id = get_chat_id()
    if not chat_id:
        return

    forecast = await get_48h_forecast()
    triggered = evaluate_rules(forecast)

    for alert in triggered:
        rule = alert["rule"]
        message_text = await asyncio.to_thread(format_proactive_alert, alert)
        keyboard = InlineKeyboardMarkup([
            [
                InlineKeyboardButton("Done", callback_data=f"done:{rule['id']}:{rule['item_name']}"),
                InlineKeyboardButton("Snooze 48h", callback_data=f"snooze:{rule['id']}"),
            ]
        ])
        await context.bot.send_message(chat_id=chat_id, text=message_text, reply_markup=keyboard)
        mark_rule_triggered(rule["id"])

        # One-off clock reminders deactivate automatically after firing once
        if rule["trigger_type"] == "scheduled_time":
            deactivate_rule(rule["id"])


async def check_now_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Manually triggers the rule evaluator right away."""
    save_chat_id(update.effective_chat.id)
    await update.message.reply_text("Checking weather forecast and rules...")
    await run_proactive_check(context)


async def handle_location(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Saves coordinates when you tap 'Share My Location' or send a location pin."""
    msg = update.effective_message
    if not msg or not msg.location:
        return

    loc = msg.location
    save_chat_id(update.effective_chat.id)
    save_location(loc.latitude, loc.longitude)

    # Only send a confirmation reply on the initial pin (avoid spamming during Live Location moves)
    if update.message:
        await update.message.reply_text(
            f"Location saved ({loc.latitude:.4f}, {loc.longitude:.4f}). "
            "Future weather forecasts and pre-freeze rules will use this location.",
            reply_markup=ReplyKeyboardRemove(),
        )


async def handle_button(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handles 'Done' and 'Snooze 48h' inline button clicks."""
    query = update.callback_query
    await query.answer()
    parts = query.data.split(":")
    action = parts[0]
    rule_id = int(parts[1])

    if action == "snooze":
        snooze_rule(rule_id, hours=48)
        await query.edit_message_text(f"{query.message.text}\n\nSnoozed for 48 hours.")
    elif action == "done":
        item_name = parts[2]
        today = datetime.now(timezone.utc).date().isoformat()
        upsert_item(item_name, "vehicle", {"last_wash_date": today})
        snooze_rule(rule_id, hours=72)
        await query.edit_message_text(f"{query.message.text}\n\nMarked done ({today}).")


async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Routes free-text chat messages to Gemini with live weather context."""
    save_chat_id(update.effective_chat.id)
    await update.message.chat.send_action("typing")
    forecast = await get_48h_forecast()
    reply = await asyncio.to_thread(chat_with_assistant, update.message.text, forecast)
    await update.message.reply_text(reply)


def main() -> None:
    """Initializes SQLite, registers handlers, starts the 30s background checker, and polls Telegram."""
    init_db()
    app = Application.builder().token(os.environ["TELEGRAM_BOT_TOKEN"]).build()

    app.add_handler(CommandHandler("start", start_cmd))
    app.add_handler(CommandHandler("status", status_cmd))
    app.add_handler(CommandHandler("check", check_now_cmd))
    app.add_handler(CallbackQueryHandler(handle_button))
    app.add_handler(MessageHandler(filters.LOCATION, handle_location))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))

    # Check rules every 30 seconds so scheduled_time reminders trigger right on time
    app.job_queue.run_repeating(run_proactive_check, interval=30, first=10)

    logger.info("Bot is running...")
    app.run_polling()


if __name__ == "__main__":
    main()