#!/usr/bin/env python3
"""
Log a meal for the secondary patient from a natural-language description.
Used by an upstream agent / chat handler when the secondary patient reports
what they ate. Reads SECONDARY_DB_PATH from config so the same routing
rules as the glucose poller apply.

Usage:
    python3 log_secondary_meal.py --description "2 eggs and toast" [--time "2026-04-13 09:30"]
    python3 log_secondary_meal.py --description "lunch: chicken salad, 1pm"
    python3 log_secondary_meal.py --list  # show recent meals
"""
import argparse
import json
import sqlite3
import sys
from datetime import datetime, timezone

from config import SECONDARY_DB_PATH


def _db_path() -> str:
    if not SECONDARY_DB_PATH:
        sys.exit(
            "SECONDARY_DB_PATH is not configured. "
            "Set SECONDARY_PATIENT_ID (and optionally SECONDARY_DB_FILE) in your environment."
        )
    return SECONDARY_DB_PATH


def log_meal(description: str, timestamp: str | None = None) -> int:
    """Insert a free-text meal log for the secondary patient. Returns row ID."""
    if timestamp is None:
        timestamp = datetime.now(timezone.utc).isoformat()
    else:
        try:
            dt = datetime.fromisoformat(timestamp)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            timestamp = dt.isoformat()
        except ValueError:
            timestamp = datetime.now(timezone.utc).isoformat()

    conn = sqlite3.connect(_db_path())
    try:
        cursor = conn.execute(
            "INSERT INTO meals (timestamp, description, food_items, notes) VALUES (?, ?, ?, ?)",
            (timestamp, description, json.dumps([]), "text-log"),
        )
        conn.commit()
        row_id = cursor.lastrowid
        print(f"Logged meal #{row_id}: {description!r} at {timestamp}")
        return row_id
    finally:
        conn.close()


def list_meals(limit: int = 10) -> None:
    """Print recent meals from the secondary patient's database."""
    conn = sqlite3.connect(_db_path())
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            "SELECT id, timestamp, description, calories FROM meals ORDER BY timestamp DESC LIMIT ?",
            (limit,),
        ).fetchall()
        if not rows:
            print("No meals logged yet.")
            return
        for r in rows:
            cal = f"  {r['calories']:.0f} kcal" if r['calories'] else ""
            print(f"  #{r['id']} {r['timestamp'][:16]}  {r['description']}{cal}")
    finally:
        conn.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Log meals for the secondary patient")
    parser.add_argument("--description", "-d", help="Meal description")
    parser.add_argument("--time", "-t", help="Timestamp (ISO or natural, default: now)")
    parser.add_argument("--list", "-l", action="store_true", help="List recent meals")
    args = parser.parse_args()

    if args.list:
        list_meals()
    elif args.description:
        log_meal(args.description, args.time)
    else:
        parser.print_help()
        sys.exit(1)
