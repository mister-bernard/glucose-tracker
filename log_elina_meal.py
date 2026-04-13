#!/usr/bin/env python3
"""
Log a meal for Elina from natural language description.
Used by the session-elina agent when Elina reports what she ate.

Usage:
    python3 log_elina_meal.py --description "2 eggs and toast" [--time "2026-04-13 09:30"]
    python3 log_elina_meal.py --description "lunch: chicken salad, 1pm"
    python3 log_elina_meal.py --list  # show recent meals
"""
import argparse
import json
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

PROJECT_DIR = Path(__file__).parent
ELINA_DB = PROJECT_DIR / "health-elina.db"


def log_meal(description: str, timestamp: str | None = None) -> int:
    """Insert a free-text meal log for Elina. Returns row ID."""
    if timestamp is None:
        timestamp = datetime.now(timezone.utc).isoformat()
    else:
        # Normalize: if no timezone info, assume UTC
        try:
            dt = datetime.fromisoformat(timestamp)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            timestamp = dt.isoformat()
        except ValueError:
            timestamp = datetime.now(timezone.utc).isoformat()

    conn = sqlite3.connect(ELINA_DB)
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
    """Print recent meals."""
    conn = sqlite3.connect(ELINA_DB)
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
    parser = argparse.ArgumentParser(description="Log meals for Elina")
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
