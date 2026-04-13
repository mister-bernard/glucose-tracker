"""SQLite database schema and operations for glucose/meal tracking."""

import json
import logging
import sqlite3
from contextlib import contextmanager

import os
from config import DB_PATH

ELINA_DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "health-elina.db")

logger = logging.getLogger(__name__)

SCHEMA = """
CREATE TABLE IF NOT EXISTS glucose_readings (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp   TEXT NOT NULL UNIQUE,
    value_mgdl  REAL NOT NULL,
    trend       TEXT,
    sensor_id   TEXT,
    raw_json    TEXT
);

CREATE TABLE IF NOT EXISTS meals (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp       TEXT NOT NULL,
    photo_file_id   TEXT,
    description     TEXT,
    food_items      TEXT,
    calories        REAL,
    carbs_g         REAL,
    protein_g       REAL,
    fat_g           REAL,
    fiber_g         REAL,
    estimated_gi    REAL,
    notes           TEXT
);

CREATE TABLE IF NOT EXISTS glucose_spikes (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    meal_id         INTEGER REFERENCES meals(id),
    spike_start_ts  TEXT,
    spike_peak_ts   TEXT,
    baseline_mgdl   REAL,
    peak_mgdl       REAL,
    delta_mgdl      REAL,
    time_to_peak_min INTEGER
);

CREATE INDEX IF NOT EXISTS idx_glucose_ts ON glucose_readings(timestamp);
CREATE INDEX IF NOT EXISTS idx_meals_ts   ON meals(timestamp);
"""


@contextmanager
def get_db(db_path: str | None = None):
    """Context manager for database connections with WAL mode."""
    conn = sqlite3.connect(db_path or DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db(db_path: str | None = None):
    """Create tables and indexes if they don't exist."""
    with get_db(db_path) as conn:
        conn.executescript(SCHEMA)
    logger.info("Database initialized at %s", db_path or DB_PATH)


def insert_glucose_reading(timestamp: str, value_mgdl: float, trend: str | None = None,
                           sensor_id: str | None = None, raw_json: str | None = None,
                           db_path: str | None = None) -> int | None:
    """Insert a glucose reading, skipping duplicates (UNIQUE on timestamp)."""
    try:
        with get_db(db_path) as conn:
            cursor = conn.execute(
                "INSERT INTO glucose_readings (timestamp, value_mgdl, trend, sensor_id, raw_json) "
                "VALUES (?, ?, ?, ?, ?)",
                (timestamp, value_mgdl, trend, sensor_id, raw_json),
            )
            return cursor.lastrowid
    except sqlite3.IntegrityError:
        return None


def insert_meal(timestamp: str, photo_file_id: str | None, description: str,
                food_items: list, calories: float, carbs_g: float, protein_g: float,
                fat_g: float, fiber_g: float, estimated_gi: float | None,
                notes: str = "") -> int:
    """Insert a meal record. Returns the new meal ID."""
    with get_db() as conn:
        cursor = conn.execute(
            "INSERT INTO meals (timestamp, photo_file_id, description, food_items, "
            "calories, carbs_g, protein_g, fat_g, fiber_g, estimated_gi, notes) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (timestamp, photo_file_id, description, json.dumps(food_items),
             calories, carbs_g, protein_g, fat_g, fiber_g, estimated_gi, notes),
        )
        meal_id = cursor.lastrowid
    logger.info("Inserted meal %d: %s", meal_id, description)
    return meal_id


def insert_spike(meal_id: int, spike_start_ts: str, spike_peak_ts: str,
                 baseline_mgdl: float, peak_mgdl: float, delta_mgdl: float,
                 time_to_peak_min: int) -> int:
    """Insert a glucose spike record. Returns the new spike ID."""
    with get_db() as conn:
        cursor = conn.execute(
            "INSERT INTO glucose_spikes (meal_id, spike_start_ts, spike_peak_ts, "
            "baseline_mgdl, peak_mgdl, delta_mgdl, time_to_peak_min) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (meal_id, spike_start_ts, spike_peak_ts, baseline_mgdl,
             peak_mgdl, delta_mgdl, time_to_peak_min),
        )
        spike_id = cursor.lastrowid
    logger.info("Inserted spike %d for meal %d: +%.0f mg/dL", spike_id, meal_id, delta_mgdl)
    return spike_id


def get_recent_glucose(limit: int = 5) -> list[dict]:
    """Get the most recent glucose readings, newest first."""
    with get_db() as conn:
        rows = conn.execute(
            "SELECT timestamp, value_mgdl, trend FROM glucose_readings "
            "ORDER BY timestamp DESC LIMIT ?",
            (limit,),
        ).fetchall()
    return [dict(r) for r in rows]


def get_today_meals() -> list[dict]:
    """Get all meals logged today (UTC)."""
    with get_db() as conn:
        rows = conn.execute(
            "SELECT id, timestamp, description, calories, carbs_g, protein_g, fat_g, "
            "fiber_g, estimated_gi FROM meals "
            "WHERE date(timestamp) = date('now') ORDER BY timestamp",
        ).fetchall()
    return [dict(r) for r in rows]


def get_spike_leaderboard(limit: int = 5) -> list[dict]:
    """Get top glucose spikes with meal descriptions, sorted by delta descending."""
    with get_db() as conn:
        rows = conn.execute(
            "SELECT s.delta_mgdl, s.time_to_peak_min, s.baseline_mgdl, s.peak_mgdl, "
            "m.description FROM glucose_spikes s "
            "JOIN meals m ON s.meal_id = m.id "
            "ORDER BY s.delta_mgdl DESC LIMIT ?",
            (limit,),
        ).fetchall()
    return [dict(r) for r in rows]


def get_glucose_in_window(start_ts, end_ts) -> list[dict]:
    """Get glucose readings within a time window (inclusive)."""
    start_str = start_ts.isoformat() if hasattr(start_ts, 'isoformat') else str(start_ts)
    end_str = end_ts.isoformat() if hasattr(end_ts, 'isoformat') else str(end_ts)
    with get_db() as conn:
        rows = conn.execute(
            "SELECT timestamp, value_mgdl, trend FROM glucose_readings "
            "WHERE timestamp >= ? AND timestamp <= ? ORDER BY timestamp",
            (start_str, end_str),
        ).fetchall()
    return [dict(r) for r in rows]


def get_meals_in_range(start_ts: str, end_ts: str) -> list[dict]:
    """Get meals within a date range for reporting."""
    with get_db() as conn:
        rows = conn.execute(
            "SELECT id, timestamp, description, calories, carbs_g, protein_g, fat_g, "
            "fiber_g, estimated_gi FROM meals "
            "WHERE timestamp >= ? AND timestamp <= ? ORDER BY timestamp",
            (start_ts, end_ts),
        ).fetchall()
    return [dict(r) for r in rows]


def get_glucose_stats_in_range(start_ts: str, end_ts: str) -> dict:
    """Get glucose statistics for a date range."""
    with get_db() as conn:
        row = conn.execute(
            "SELECT COUNT(*) as count, AVG(value_mgdl) as avg, "
            "MIN(value_mgdl) as min, MAX(value_mgdl) as max FROM glucose_readings "
            "WHERE timestamp >= ? AND timestamp <= ?",
            (start_ts, end_ts),
        ).fetchone()
        in_range = conn.execute(
            "SELECT COUNT(*) as count FROM glucose_readings "
            "WHERE timestamp >= ? AND timestamp <= ? "
            "AND value_mgdl >= 70 AND value_mgdl <= 140",
            (start_ts, end_ts),
        ).fetchone()
    total = row["count"] or 0
    return {
        "count": total,
        "avg": row["avg"],
        "min": row["min"],
        "max": row["max"],
        "time_in_range_pct": round(in_range["count"] / total * 100) if total else 0,
    }


def get_spikes_in_range(start_ts: str, end_ts: str) -> list[dict]:
    """Get spikes within a date range."""
    with get_db() as conn:
        rows = conn.execute(
            "SELECT s.delta_mgdl, s.time_to_peak_min, s.baseline_mgdl, s.peak_mgdl, "
            "m.description FROM glucose_spikes s "
            "JOIN meals m ON s.meal_id = m.id "
            "WHERE s.spike_start_ts >= ? AND s.spike_start_ts <= ? "
            "ORDER BY s.delta_mgdl DESC",
            (start_ts, end_ts),
        ).fetchall()
    return [dict(r) for r in rows]
