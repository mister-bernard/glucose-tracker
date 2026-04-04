"""Glucose spike correlation — compare post-meal readings against pre-meal baseline."""

import logging
import statistics
from datetime import datetime, timedelta, timezone

from db import get_glucose_in_window

logger = logging.getLogger(__name__)


def find_spike_for_meal(meal_id: int, meal_ts: str) -> dict | None:
    """Find glucose spike for a meal.

    Compares the peak glucose in 15-120 min after the meal against
    the median of readings in the 15 min before the meal.
    """
    meal_time = datetime.fromisoformat(meal_ts)
    if meal_time.tzinfo is None:
        meal_time = meal_time.replace(tzinfo=timezone.utc)

    # Baseline: 15 min before meal
    baseline_start = meal_time - timedelta(minutes=15)
    baseline_readings = get_glucose_in_window(baseline_start, meal_time)
    if not baseline_readings:
        logger.debug("No baseline readings for meal %d at %s", meal_id, meal_ts)
        return None
    baseline = statistics.median(r["value_mgdl"] for r in baseline_readings)

    # Peak window: 15-120 min after meal
    post_start = meal_time + timedelta(minutes=15)
    post_end = meal_time + timedelta(minutes=120)
    post_readings = get_glucose_in_window(post_start, post_end)
    if not post_readings:
        logger.debug("No post-meal readings for meal %d at %s", meal_id, meal_ts)
        return None

    peak_reading = max(post_readings, key=lambda r: r["value_mgdl"])
    peak_time = datetime.fromisoformat(peak_reading["timestamp"])
    if peak_time.tzinfo is None:
        peak_time = peak_time.replace(tzinfo=timezone.utc)
    delta = peak_reading["value_mgdl"] - baseline

    logger.info("Meal %d spike: baseline=%.0f, peak=%.0f, delta=%.0f",
                meal_id, baseline, peak_reading["value_mgdl"], delta)

    return {
        "spike_start_ts": meal_ts,
        "spike_peak_ts": peak_reading["timestamp"],
        "baseline_mgdl": baseline,
        "peak_mgdl": peak_reading["value_mgdl"],
        "delta_mgdl": delta,
        "time_to_peak_min": int((peak_time - meal_time).total_seconds() / 60),
    }
