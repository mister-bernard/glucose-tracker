"""Telegram bot for meal logging and glucose tracking commands."""

import io
import logging
from datetime import datetime, timedelta, timezone

from telegram import Update
from telegram.ext import (
    ApplicationBuilder,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from config import GLUCOSE_SPIKE_THRESHOLD, TELEGRAM_ALLOWED_CHAT_ID, TELEGRAM_BOT_TOKEN
from correlator import find_spike_for_meal
from db import (
    get_glucose_stats_in_range,
    get_meals_in_range,
    get_recent_glucose,
    get_spike_leaderboard,
    get_spikes_in_range,
    get_today_meals,
    insert_meal,
    insert_spike,
)
from meal_analyzer import analyze_meal_photo, analyze_meal_text

logger = logging.getLogger(__name__)

ALLOWED_ID = TELEGRAM_ALLOWED_CHAT_ID


def owner_only(func):
    """Decorator: silently ignore messages from non-owners."""
    async def wrapper(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        if update.effective_chat.id != ALLOWED_ID:
            return
        return await func(update, ctx)
    wrapper.__name__ = func.__name__
    return wrapper


@owner_only
async def handle_photo(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Analyze a food photo and log the meal."""
    await update.message.reply_text("Analyzing your meal...")

    photo = update.message.photo[-1]
    file = await ctx.bot.get_file(photo.file_id)
    buf = io.BytesIO()
    await file.download_to_memory(buf)
    image_bytes = buf.getvalue()

    user_note = update.message.caption or ""
    timestamp = datetime.now(timezone.utc).isoformat()

    try:
        nutrition = analyze_meal_photo(image_bytes, user_note)
    except Exception:
        logger.exception("Meal analysis failed")
        await update.message.reply_text(
            "Analysis temporarily unavailable, please try again in a minute."
        )
        return

    totals = nutrition.get("totals", {})
    meal_id = insert_meal(
        timestamp=timestamp,
        photo_file_id=photo.file_id,
        description=nutrition.get("description", ""),
        food_items=nutrition.get("food_items", []),
        calories=totals.get("calories", 0),
        carbs_g=totals.get("carbs_g", 0),
        protein_g=totals.get("protein_g", 0),
        fat_g=totals.get("fat_g", 0),
        fiber_g=totals.get("fiber_g", 0),
        estimated_gi=totals.get("estimated_gi"),
        notes=nutrition.get("notes", ""),
    )

    # Get current glucose for context
    recent = get_recent_glucose(limit=1)
    glucose_context = ""
    if recent:
        r = recent[0]
        glucose_context = f"\n\nCurrent glucose: {r['value_mgdl']:.0f} mg/dL ({r['trend'] or ''})"

    # Build reply
    items_text = "\n".join(
        f"  - {item['name']} ~{item.get('portion_estimate', '?')} "
        f"-- {item.get('calories', 0):.0f} kcal, GI {item.get('glycemic_index', '?')}"
        for item in nutrition.get("food_items", [])
    )

    gi = totals.get("estimated_gi")
    if gi is not None:
        gi_label = "Low" if gi < 55 else ("Medium" if gi < 70 else "High")
        gi_text = f"  Fibre: {totals.get('fiber_g', 0):.1f}g  |  Est. GI: {gi_label} ({gi:.0f})"
    else:
        gi_text = f"  Fibre: {totals.get('fiber_g', 0):.1f}g"

    reply = (
        f"{nutrition.get('description', 'Meal logged')}\n\n"
        f"{items_text}\n\n"
        f"Totals:\n"
        f"  Calories: {totals.get('calories', 0):.0f} kcal\n"
        f"  Carbs: {totals.get('carbs_g', 0):.1f}g  |  "
        f"Protein: {totals.get('protein_g', 0):.1f}g  |  "
        f"Fat: {totals.get('fat_g', 0):.1f}g\n"
        f"{gi_text}"
        f"{glucose_context}"
    )

    if nutrition.get("notes"):
        reply += f"\n\nNote: {nutrition['notes']}"

    await update.message.reply_text(reply)
    logger.info("Logged meal %d: %s", meal_id, nutrition.get("description", ""))

    # Schedule spike check in 90 minutes
    ctx.job_queue.run_once(
        lambda job_ctx: _check_spike(job_ctx, meal_id, timestamp),
        when=90 * 60,
        name=f"spike_check_{meal_id}",
    )


async def _check_spike(ctx, meal_id: int, meal_ts: str):
    """Called 90 min after meal logging to compute spike if data available."""
    try:
        spike = find_spike_for_meal(meal_id, meal_ts)
        if spike and spike["delta_mgdl"] >= GLUCOSE_SPIKE_THRESHOLD:
            insert_spike(meal_id=meal_id, **spike)
            await ctx.bot.send_message(
                chat_id=ALLOWED_ID,
                text=(
                    f"Post-meal spike detected!\n"
                    f"  +{spike['delta_mgdl']:.0f} mg/dL "
                    f"({spike['baseline_mgdl']:.0f} -> {spike['peak_mgdl']:.0f})\n"
                    f"  Time to peak: {spike['time_to_peak_min']} min"
                ),
            )
            logger.info("Spike alert sent for meal %d: +%.0f mg/dL",
                        meal_id, spike["delta_mgdl"])
    except Exception:
        logger.exception("Spike check failed for meal %d", meal_id)


@owner_only
async def handle_text_meal(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Analyze a text-described meal and log it."""
    await update.message.reply_text("Analyzing your meal...")

    description = update.message.text.strip()
    timestamp = datetime.now(timezone.utc).isoformat()

    try:
        nutrition = analyze_meal_text(description)
    except Exception:
        logger.exception("Text meal analysis failed")
        await update.message.reply_text(
            "Analysis temporarily unavailable, please try again in a minute."
        )
        return

    totals = nutrition.get("totals", {})
    meal_id = insert_meal(
        timestamp=timestamp,
        photo_file_id=None,
        description=nutrition.get("description", ""),
        food_items=nutrition.get("food_items", []),
        calories=totals.get("calories", 0),
        carbs_g=totals.get("carbs_g", 0),
        protein_g=totals.get("protein_g", 0),
        fat_g=totals.get("fat_g", 0),
        fiber_g=totals.get("fiber_g", 0),
        estimated_gi=totals.get("estimated_gi"),
        notes=nutrition.get("notes", ""),
    )

    # Get current glucose for context
    recent = get_recent_glucose(limit=1)
    glucose_context = ""
    if recent:
        r = recent[0]
        glucose_context = f"\n\nCurrent glucose: {r['value_mgdl']:.0f} mg/dL ({r['trend'] or ''})"

    # Build reply
    items_text = "\n".join(
        f"  - {item['name']} ~{item.get('portion_estimate', '?')} "
        f"-- {item.get('calories', 0):.0f} kcal, GI {item.get('glycemic_index', '?')}"
        for item in nutrition.get("food_items", [])
    )

    gi = totals.get("estimated_gi")
    if gi is not None:
        gi_label = "Low" if gi < 55 else ("Medium" if gi < 70 else "High")
        gi_text = f"  Fibre: {totals.get('fiber_g', 0):.1f}g  |  Est. GI: {gi_label} ({gi:.0f})"
    else:
        gi_text = f"  Fibre: {totals.get('fiber_g', 0):.1f}g"

    reply = (
        f"{nutrition.get('description', 'Meal logged')}\n\n"
        f"{items_text}\n\n"
        f"Totals:\n"
        f"  Calories: {totals.get('calories', 0):.0f} kcal\n"
        f"  Carbs: {totals.get('carbs_g', 0):.1f}g  |  "
        f"Protein: {totals.get('protein_g', 0):.1f}g  |  "
        f"Fat: {totals.get('fat_g', 0):.1f}g\n"
        f"{gi_text}"
        f"{glucose_context}"
    )

    if nutrition.get("notes"):
        reply += f"\n\nNote: {nutrition['notes']}"

    await update.message.reply_text(reply)
    logger.info("Logged text meal %d: %s", meal_id, nutrition.get("description", ""))

    # Schedule spike check in 90 minutes
    ctx.job_queue.run_once(
        lambda job_ctx: _check_spike(job_ctx, meal_id, timestamp),
        when=90 * 60,
        name=f"spike_check_{meal_id}",
    )


@owner_only
async def cmd_stats(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Show today's summary: meals, calories, carbs, time in range."""
    meals = get_today_meals()
    total_cal = sum(m["calories"] or 0 for m in meals)
    total_carbs = sum(m["carbs_g"] or 0 for m in meals)
    recent = get_recent_glucose(limit=48)
    in_range = [r for r in recent if 70 <= r["value_mgdl"] <= 140]
    tir = round(len(in_range) / len(recent) * 100) if recent else 0
    current = f"{recent[0]['value_mgdl']:.0f}" if recent else "?"

    reply = (
        f"Today's summary\n\n"
        f"Meals logged: {len(meals)}\n"
        f"  Total calories: {total_cal:.0f} kcal\n"
        f"  Total carbs: {total_carbs:.1f}g\n\n"
        f"Glucose (last 4h):\n"
        f"  Current: {current} mg/dL\n"
        f"  Time in range (70-140): {tir}%"
    )
    await update.message.reply_text(reply)


@owner_only
async def cmd_last(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Show the last 5 glucose readings."""
    readings = get_recent_glucose(limit=5)
    if not readings:
        await update.message.reply_text("No glucose readings yet.")
        return
    lines = [
        f"  {r['timestamp'][11:16]}  {r['value_mgdl']:.0f} mg/dL  {r['trend'] or ''}"
        for r in readings
    ]
    await update.message.reply_text("Last 5 readings:\n" + "\n".join(lines))


@owner_only
async def cmd_spikes(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Show top 5 meal-spike correlations."""
    spikes = get_spike_leaderboard(limit=5)
    if not spikes:
        await update.message.reply_text("No spike correlations yet. Give it a few meals.")
        return
    lines = [
        f"  +{s['delta_mgdl']:.0f} mg/dL in {s['time_to_peak_min']}min -- {s['description']}"
        for s in spikes
    ]
    await update.message.reply_text("Top glucose spikes by meal:\n" + "\n".join(lines))


@owner_only
async def cmd_report(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Generate a 7-day markdown summary report."""
    now = datetime.now(timezone.utc)
    start = (now - timedelta(days=7)).isoformat()
    end = now.isoformat()

    glucose_stats = get_glucose_stats_in_range(start, end)
    meals = get_meals_in_range(start, end)
    spikes = get_spikes_in_range(start, end)

    total_cal = sum(m["calories"] or 0 for m in meals)
    total_carbs = sum(m["carbs_g"] or 0 for m in meals)
    total_protein = sum(m["protein_g"] or 0 for m in meals)
    total_fat = sum(m["fat_g"] or 0 for m in meals)

    report = f"7-Day Report ({start[:10]} to {end[:10]})\n\n"

    # Glucose section
    report += "GLUCOSE\n"
    if glucose_stats["count"]:
        report += (
            f"  Readings: {glucose_stats['count']}\n"
            f"  Average: {glucose_stats['avg']:.0f} mg/dL\n"
            f"  Range: {glucose_stats['min']:.0f} - {glucose_stats['max']:.0f} mg/dL\n"
            f"  Time in range (70-140): {glucose_stats['time_in_range_pct']}%\n"
        )
    else:
        report += "  No readings\n"

    # Nutrition section
    report += f"\nNUTRITION\n"
    report += f"  Meals logged: {len(meals)}\n"
    if meals:
        days = 7
        report += (
            f"  Total calories: {total_cal:.0f} kcal ({total_cal / days:.0f}/day avg)\n"
            f"  Total carbs: {total_carbs:.0f}g  |  "
            f"Protein: {total_protein:.0f}g  |  Fat: {total_fat:.0f}g\n"
        )

    # Spikes section
    report += f"\nSPIKES ({len(spikes)} detected)\n"
    if spikes:
        for s in spikes[:5]:
            report += (
                f"  +{s['delta_mgdl']:.0f} mg/dL in {s['time_to_peak_min']}min "
                f"-- {s['description']}\n"
            )
    else:
        report += "  None detected\n"

    await update.message.reply_text(report)
    logger.info("7-day report generated")


def build_bot():
    """Build and configure the Telegram bot application."""
    app = ApplicationBuilder().token(TELEGRAM_BOT_TOKEN).build()
    app.add_handler(MessageHandler(filters.PHOTO, handle_photo))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text_meal))
    app.add_handler(CommandHandler("stats", cmd_stats))
    app.add_handler(CommandHandler("last", cmd_last))
    app.add_handler(CommandHandler("spikes", cmd_spikes))
    app.add_handler(CommandHandler("report", cmd_report))
    logger.info("Telegram bot configured with handlers: photo, text, /stats, /last, /spikes, /report")
    return app
