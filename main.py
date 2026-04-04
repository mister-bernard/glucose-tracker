"""Entry point — starts glucose polling scheduler and Telegram bot."""

import logging
import sys

from dotenv import load_dotenv

load_dotenv()

from apscheduler.schedulers.background import BackgroundScheduler

from db import init_db
from glucose_poller import poll_glucose
from telegram_bot import build_bot

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
    handlers=[logging.StreamHandler(sys.stdout)],
)
logger = logging.getLogger(__name__)


def main():
    logger.info("Starting glucose tracker")
    init_db()

    # Start glucose polling scheduler (background thread — doesn't conflict with asyncio)
    scheduler = BackgroundScheduler()
    scheduler.add_job(
        poll_glucose, "interval", minutes=5,
        id="glucose_poll", misfire_grace_time=60,
    )
    scheduler.start()
    logger.info("Glucose polling scheduled every 5 minutes")

    # Run first poll immediately
    try:
        poll_glucose()
    except Exception:
        logger.exception("Initial glucose poll failed (will retry in 5 min)")

    # Start Telegram bot — run_polling() manages its own event loop
    bot = build_bot()
    logger.info("Starting Telegram bot polling")
    bot.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
