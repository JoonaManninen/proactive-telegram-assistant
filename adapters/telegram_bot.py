import asyncio
import logging
import os
from datetime import datetime, timezone
from dotenv import load_dotenv
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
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
    get_all_state,
    get_chat_id,
    init_db,
    mark_rule_triggered,
    save_chat_id,
    snooze_rule,
    upsert_item,
)
from core.evaluator import evaluate_rules
from core.weather import get_48h_forecast

# Load GEMINI_API_KEY and TELEGRAM_BOT_TOKEN from the .env file
load_dotenv()
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("telegram-adapter")


async def start_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Runs when you send /start. Saves your chat_id so proactive alerts know where to go."""
    save_chat_id(update.effective_chat.id)
    await update.message.reply_text(
        "Proactive Assistant connected! I'm tracking your car's oil interval and local weather windows.\n\n"
        "Try telling me:\n"
        "• 'My odometer is now 144,200 km'\n"
        "• 'Remind me to bring balcony plants inside if temp drops below 2C'\n"
        "• Send /check to run a proactive check right now."
    )


async def status_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Runs when you send /status. Displays everything currently saved in SQLite."""
    state = get_all_state()
    await update.message.reply_text(
        f"Current State:\n{state['items']}\n\nActive Rules: {len(state['rules'])}"
    )


async def run_proactive_check(context: ContextTypes.DEFAULT_TYPE) -> None:
    """
    Background worker that runs automatically every 6 hours (or when you send /check):
    1. Fetches the 48h weather forecast.
    2. Evaluates all rules in SQLite.
    3. Sends a Telegram message with 'Done' and 'Snooze 48h' buttons for any triggered rule.
    """
    chat_id = get_chat_id()
    if not chat_id:
        return

    forecast = await get_48h_forecast()
    triggered = evaluate_rules(forecast)

    for alert in triggered:
        rule = alert["rule"]
        # Run Gemini formatting in a background thread so Telegram stays responsive
        message_text = await asyncio.to_thread(format_proactive_alert, alert)
        keyboard = InlineKeyboardMarkup([
            [
                InlineKeyboardButton("Done", callback_data=f"done:{rule['id']}:{rule['item_name']}"),
                InlineKeyboardButton("Snooze 48h", callback_data=f"snooze:{rule['id']}"),
            ]
        ])
        await context.bot.send_message(chat_id=chat_id, text=message_text, reply_markup=keyboard)
        mark_rule_triggered(rule["id"])


async def check_now_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Runs when you send /check—manually triggers the background rule check right away."""
    save_chat_id(update.effective_chat.id)
    await update.message.reply_text("Checking weather forecast and rules...")
    await run_proactive_check(context)


async def handle_button(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Runs when you tap 'Done' or 'Snooze 48h' under an alert message."""
    query = update.callback_query
    await query.answer()  # Stops the loading spinner on the Telegram button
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
    """Runs for every normal text message you send to the bot."""
    save_chat_id(update.effective_chat.id)
    await update.message.chat.send_action("typing")
    forecast = await get_48h_forecast()
    # Offload the synchronous Gemini API call to a worker thread so the bot never freezes
    reply = await asyncio.to_thread(chat_with_assistant, update.message.text, forecast)
    await update.message.reply_text(reply)


def main() -> None:
    """Entry point: initializes SQLite, registers commands/handlers, starts the scheduler, and polls Telegram."""
    init_db()
    app = Application.builder().token(os.environ["TELEGRAM_BOT_TOKEN"]).build()

    # Register slash commands, inline button clicks, and normal text messages
    app.add_handler(CommandHandler("start", start_cmd))
    app.add_handler(CommandHandler("status", status_cmd))
    app.add_handler(CommandHandler("check", check_now_cmd))
    app.add_handler(CallbackQueryHandler(handle_button))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))

    # Schedule run_proactive_check to run every 21,600 seconds (6 hours), starting 15s after boot
    app.job_queue.run_repeating(run_proactive_check, interval=21600, first=15)

    logger.info("Bot is running...")
    app.run_polling()


if __name__ == "__main__":
    main()