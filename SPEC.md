# Glucose & Meal Tracking System — Implementation Prompt

> **To the implementer (OpenClaw):** This is a complete engineering specification. Build and deploy everything described below. Make all decisions needed to ship a working system. Ask only if a credential or secret is genuinely missing.

---

## Overview

Build a personal health tracking system with two integrated components:

1. **Glucose pipeline** — polls the LibreLinkUp API every 5 minutes, stores readings in SQLite, and exposes them for analysis.
2. **Telegram meal-logging bot** — accepts food photos in a private Telegram channel, analyzes them with Claude Vision, stores structured nutrition data, and correlates meals with glucose spikes.

Both components write to the same SQLite database and share a unified analysis layer.

---

## Data export: which Abbott app to enable

In the Libre by Abbott app → **Connected Apps**, enable **LibreLinkUp** (not LibreView, not LibreDataShare).

**Why LibreLinkUp:**
- LibreView is for sharing with doctors; its data is accessible via CSV export only (manual, no API).
- LibreDataShare is for third-party medical integrations (e.g., insulin pumps); not relevant here.
- **LibreLinkUp has an unofficial but well-documented REST API** with active Python libraries (`pylibrelinkup`), polling every ~5 minutes, giving near-real-time access to glucose readings programmatically.

**Setup in app:**
1. In Libre by Abbott → Connected Apps → LibreLinkUp → tap to enable.
2. Download the LibreLinkUp app (or create an account at librelinkup.com) using the **same LibreView credentials**.
3. In LibreLinkUp, add yourself as a "follower" of your own account (you need two separate accounts: one as the sensor user, one as the LibreLinkUp follower/watcher). The polling script authenticates as the follower account.

---

## Tech stack

| Layer | Choice | Reason |
|---|---|---|
| Language | Python 3.11+ | `pylibrelinkup` requires it |
| Database | SQLite (single file `health.db`) | Zero-ops, portable, sufficient for personal use |
| Glucose client | `pylibrelinkup` (PyPI) | Active library, MIT license, wraps LibreLinkUp API |
| Meal analysis | Anthropic Claude API (`claude-sonnet-4-20250514`) with vision | Best food recognition accuracy |
| Telegram bot | `python-telegram-bot` v21+ | Async, well-maintained |
| Scheduler | `APScheduler` | In-process cron-style polling |
| Hosting | Single Python process, run via `systemd` or `screen` on any Linux VPS | Simple, no containers needed |

---

## Project structure

```
glucose_tracker/
├── main.py                  # Entry point — starts both scheduler and Telegram bot
├── config.py                # All secrets/settings loaded from .env
├── db.py                    # SQLite schema + all DB operations
├── glucose_poller.py        # LibreLinkUp polling loop
├── meal_analyzer.py         # Claude Vision food analysis
├── telegram_bot.py          # Telegram bot handlers
├── correlator.py            # Glucose spike correlation logic
├── requirements.txt
├── .env                     # Never commit — contains secrets
└── health.db                # Created automatically on first run
```

---

## Environment variables (`.env`)

```env
# LibreLinkUp credentials (the FOLLOWER account, not the sensor-user account)
LLU_EMAIL=your_librelinkup_follower@email.com
LLU_PASSWORD=your_librelinkup_follower_password

# LibreLinkUp region — use "EU" for France, "US" for US accounts
LLU_REGION=EU

# Anthropic API key
ANTHROPIC_API_KEY=sk-ant-...

# Telegram
TELEGRAM_BOT_TOKEN=your_bot_token_from_BotFather
TELEGRAM_ALLOWED_CHAT_ID=your_personal_chat_id  # numeric, restricts bot to owner only

# Optional: glucose targets (mg/dL). Adjust to your personal targets.
GLUCOSE_TARGET_LOW=70
GLUCOSE_TARGET_HIGH=140
GLUCOSE_SPIKE_THRESHOLD=40  # mg/dL rise within 90 min = "spike"
```

---

## Database schema (`db.py`)

```python
"""
Create all tables on startup if they don't exist.
Never drop tables — always use CREATE IF NOT EXISTS.
"""

SCHEMA = """
CREATE TABLE IF NOT EXISTS glucose_readings (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp   TEXT NOT NULL UNIQUE,   -- ISO8601, UTC
    value_mgdl  REAL NOT NULL,
    trend       TEXT,                   -- e.g. "Flat", "Rising", "RisingRapidly"
    sensor_id   TEXT,
    raw_json    TEXT                    -- full API response blob for future use
);

CREATE TABLE IF NOT EXISTS meals (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp       TEXT NOT NULL,      -- ISO8601, UTC — when photo was sent
    photo_file_id   TEXT,               -- Telegram file_id for re-download if needed
    description     TEXT,               -- free-text from Claude
    food_items      TEXT,               -- JSON array: [{name, portion_g, gi}]
    calories        REAL,
    carbs_g         REAL,
    protein_g       REAL,
    fat_g           REAL,
    fiber_g         REAL,
    estimated_gi    REAL,               -- glycemic index 0–100, weighted average
    notes           TEXT                -- any user-appended text sent with photo
);

CREATE TABLE IF NOT EXISTS glucose_spikes (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    meal_id         INTEGER REFERENCES meals(id),
    spike_start_ts  TEXT,               -- timestamp of pre-meal baseline
    spike_peak_ts   TEXT,               -- timestamp of peak reading
    baseline_mgdl   REAL,
    peak_mgdl       REAL,
    delta_mgdl      REAL,               -- peak - baseline
    time_to_peak_min INTEGER
);

CREATE INDEX IF NOT EXISTS idx_glucose_ts ON glucose_readings(timestamp);
CREATE INDEX IF NOT EXISTS idx_meals_ts   ON meals(timestamp);
"""
```

---

## Glucose poller (`glucose_poller.py`)

```python
"""
Poll LibreLinkUp every 5 minutes. Insert new readings into DB.
Skip duplicates (UNIQUE constraint on timestamp handles this gracefully).
"""

from pylibrelinkup import PyLibreLinkUp
import os, json
from datetime import datetime, timezone
from db import insert_glucose_reading

def poll_glucose():
    client = PyLibreLinkUp(
        email=os.environ["LLU_EMAIL"],
        password=os.environ["LLU_PASSWORD"]
    )
    # pylibrelinkup handles region via the EU/US endpoint automatically.
    # For EU sensors: set the base URL to the EU endpoint.
    # See: https://github.com/robberwick/pylibrelinkup for region config.
    client.authenticate()

    patients = client.get_patients()
    if not patients:
        print("[poller] No patients found. Check LibreLinkUp connection.")
        return

    patient = patients[0]

    # Fetch latest reading
    latest = client.latest(patient_identifier=patient)
    if not latest:
        return

    # Fetch graph (last 12h) to backfill any missed readings
    graph = client.graph(patient_identifier=patient)

    readings_to_insert = []
    if graph:
        readings_to_insert.extend(graph)
    readings_to_insert.append(latest)

    for reading in readings_to_insert:
        insert_glucose_reading(
            timestamp=reading.timestamp.astimezone(timezone.utc).isoformat(),
            value_mgdl=reading.value,
            trend=str(reading.trend_arrow) if hasattr(reading, 'trend_arrow') else None,
            sensor_id=str(patient.patient_id),
            raw_json=json.dumps(reading.__dict__, default=str)
        )
```

**Scheduler setup in `main.py`:**
```python
from apscheduler.schedulers.asyncio import AsyncIOScheduler
scheduler = AsyncIOScheduler()
scheduler.add_job(poll_glucose, 'interval', minutes=5, id='glucose_poll')
scheduler.start()
```

---

## Meal analyzer (`meal_analyzer.py`)

```python
"""
Send a food photo (as base64) to Claude Vision.
Return structured nutrition data as a dict.
"""

import anthropic, base64, json, os

NUTRITION_PROMPT = """
You are a precise nutrition analyst. Analyze this meal photo and return ONLY valid JSON — no markdown, no explanation.

Required JSON structure:
{
  "description": "brief natural description of the meal",
  "food_items": [
    {
      "name": "food item name",
      "portion_estimate": "e.g. 150g, 1 cup, 1 medium slice",
      "portion_g": 150,
      "calories": 200,
      "carbs_g": 30,
      "protein_g": 8,
      "fat_g": 5,
      "fiber_g": 3,
      "glycemic_index": 55
    }
  ],
  "totals": {
    "calories": 200,
    "carbs_g": 30,
    "protein_g": 8,
    "fat_g": 5,
    "fiber_g": 3,
    "estimated_gi": 55
  },
  "confidence": "high|medium|low",
  "notes": "any caveats, e.g. sauce not visible, portion uncertain"
}

Glycemic index guidance:
- Low GI: <55 (legumes, most vegetables, most fruits, whole grains)
- Medium GI: 55–69 (basmati rice, wholemeal bread, couscous)
- High GI: 70+ (white bread, white rice, potatoes, sugary drinks)

If a food is not visible clearly, estimate conservatively. Never return null for numeric fields — use 0 if truly unknown.
""".strip()

def analyze_meal_photo(image_bytes: bytes, user_note: str = "") -> dict:
    client = anthropic.Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"])
    b64 = base64.standard_b64encode(image_bytes).decode("utf-8")

    prompt = NUTRITION_PROMPT
    if user_note:
        prompt += f"\n\nUser note about this meal: {user_note}"

    response = client.messages.create(
        model="claude-sonnet-4-20250514",
        max_tokens=1000,
        messages=[{
            "role": "user",
            "content": [
                {
                    "type": "image",
                    "source": {"type": "base64", "media_type": "image/jpeg", "data": b64}
                },
                {"type": "text", "text": prompt}
            ]
        }]
    )

    raw = response.content[0].text.strip()
    # Strip any accidental markdown fences
    if raw.startswith("```"):
        raw = raw.split("```")[1]
        if raw.startswith("json"):
            raw = raw[4:]
    return json.loads(raw.strip())
```

---

## Telegram bot (`telegram_bot.py`)

### Bot behavior

- Only responds to the owner's chat ID (`TELEGRAM_ALLOWED_CHAT_ID`).
- On receiving a **photo** (with or without caption): analyze it, store it, reply with nutrition summary + glucose context.
- On receiving `/stats`: show today's summary (calories, carbs, time in range).
- On receiving `/last`: show the last 5 glucose readings.
- On receiving `/spikes`: show top 5 meal-spike correlations from the database.
- On receiving `/report`: generate a 7-day markdown summary.

```python
from telegram import Update
from telegram.ext import ApplicationBuilder, MessageHandler, CommandHandler, filters, ContextTypes
import os, io
from datetime import datetime, timezone
from meal_analyzer import analyze_meal_photo
from correlator import find_spike_for_meal
from db import insert_meal, insert_spike, get_recent_glucose, get_today_meals, get_spike_leaderboard

ALLOWED_ID = int(os.environ["TELEGRAM_ALLOWED_CHAT_ID"])

def owner_only(func):
    """Decorator: silently ignore messages from non-owners."""
    async def wrapper(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        if update.effective_chat.id != ALLOWED_ID:
            return
        return await func(update, ctx)
    return wrapper

@owner_only
async def handle_photo(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("📸 Analyzing your meal...")

    # Download highest-resolution photo
    photo = update.message.photo[-1]
    file = await ctx.bot.get_file(photo.file_id)
    buf = io.BytesIO()
    await file.download_to_memory(buf)
    image_bytes = buf.getvalue()

    user_note = update.message.caption or ""
    timestamp = datetime.now(timezone.utc).isoformat()

    try:
        nutrition = analyze_meal_photo(image_bytes, user_note)
    except Exception as e:
        await update.message.reply_text(f"❌ Analysis failed: {e}")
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
        notes=nutrition.get("notes", "")
    )

    # Get current glucose for context
    recent = get_recent_glucose(limit=1)
    glucose_context = f"\n\n🩸 Current glucose: {recent[0]['value_mgdl']:.0f} mg/dL ({recent[0]['trend']})" if recent else ""

    # Build reply
    items_text = "\n".join(
        f"  • {item['name']} ~{item.get('portion_estimate','?')} — {item.get('calories',0):.0f} kcal, GI {item.get('glycemic_index','?')}"
        for item in nutrition.get("food_items", [])
    )

    gi = totals.get("estimated_gi")
    gi_label = "🟢 Low" if gi and gi < 55 else ("🟡 Medium" if gi and gi < 70 else "🔴 High") if gi else "?"

    reply = (
        f"🍽 **{nutrition.get('description', 'Meal logged')}**\n\n"
        f"{items_text}\n\n"
        f"**Totals:**\n"
        f"  Calories: {totals.get('calories',0):.0f} kcal\n"
        f"  Carbs: {totals.get('carbs_g',0):.1f}g  |  Protein: {totals.get('protein_g',0):.1f}g  |  Fat: {totals.get('fat_g',0):.1f}g\n"
        f"  Fibre: {totals.get('fiber_g',0):.1f}g  |  Est. GI: {gi_label} ({gi:.0f})" if gi else
        f"  Fibre: {totals.get('fiber_g',0):.1f}g\n"
    ) + glucose_context

    if nutrition.get("notes"):
        reply += f"\n\n⚠️ {nutrition['notes']}"

    await update.message.reply_text(reply, parse_mode="Markdown")

    # Schedule spike check in 90 minutes (non-blocking)
    ctx.job_queue.run_once(
        lambda ctx2: check_spike(ctx2, meal_id, timestamp),
        when=90 * 60
    )

@owner_only
async def cmd_stats(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    meals = get_today_meals()
    total_cal = sum(m["calories"] for m in meals)
    total_carbs = sum(m["carbs_g"] for m in meals)
    recent = get_recent_glucose(limit=48)  # ~4 hours at 5-min intervals
    in_range = [r for r in recent if 70 <= r["value_mgdl"] <= 140]
    tir = round(len(in_range) / len(recent) * 100) if recent else 0
    current = recent[0]["value_mgdl"] if recent else "?"

    reply = (
        f"📊 **Today's summary**\n\n"
        f"🍽 Meals logged: {len(meals)}\n"
        f"  Total calories: {total_cal:.0f} kcal\n"
        f"  Total carbs: {total_carbs:.1f}g\n\n"
        f"🩸 Glucose (last 4h):\n"
        f"  Current: {current} mg/dL\n"
        f"  Time in range (70–140): {tir}%"
    )
    await update.message.reply_text(reply, parse_mode="Markdown")

@owner_only
async def cmd_last(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    readings = get_recent_glucose(limit=5)
    if not readings:
        await update.message.reply_text("No glucose readings yet.")
        return
    lines = [f"  {r['timestamp'][11:16]}  {r['value_mgdl']:.0f} mg/dL  {r['trend'] or ''}" for r in readings]
    await update.message.reply_text("🩸 **Last 5 readings:**\n" + "\n".join(lines), parse_mode="Markdown")

@owner_only
async def cmd_spikes(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    spikes = get_spike_leaderboard(limit=5)
    if not spikes:
        await update.message.reply_text("No spike correlations yet. Give it a few meals.")
        return
    lines = [f"  +{s['delta_mgdl']:.0f} mg/dL in {s['time_to_peak_min']}min — {s['description']}" for s in spikes]
    await update.message.reply_text("⚡ **Top glucose spikes by meal:**\n" + "\n".join(lines), parse_mode="Markdown")

async def check_spike(ctx, meal_id: int, meal_ts: str):
    """Called 90 min after meal logging — compute spike if data available."""
    spike = find_spike_for_meal(meal_id, meal_ts)
    if spike and spike["delta_mgdl"] >= int(os.environ.get("GLUCOSE_SPIKE_THRESHOLD", 40)):
        insert_spike(meal_id=meal_id, **spike)
        await ctx.bot.send_message(
            chat_id=ALLOWED_ID,
            text=(
                f"⚡ **Post-meal spike detected!**\n"
                f"  +{spike['delta_mgdl']:.0f} mg/dL ({spike['baseline_mgdl']:.0f} → {spike['peak_mgdl']:.0f})\n"
                f"  Time to peak: {spike['time_to_peak_min']} min"
            ),
            parse_mode="Markdown"
        )

def build_bot():
    app = ApplicationBuilder().token(os.environ["TELEGRAM_BOT_TOKEN"]).build()
    app.add_handler(MessageHandler(filters.PHOTO, handle_photo))
    app.add_handler(CommandHandler("stats", cmd_stats))
    app.add_handler(CommandHandler("last", cmd_last))
    app.add_handler(CommandHandler("spikes", cmd_spikes))
    return app
```

---

## Spike correlator (`correlator.py`)

```python
"""
For a given meal timestamp, find the glucose peak in the 15–120 min window after,
compared to the baseline (median of readings in the 15 min before the meal).
"""

from db import get_glucose_in_window
from datetime import datetime, timedelta, timezone
import statistics

def find_spike_for_meal(meal_id: int, meal_ts: str) -> dict | None:
    meal_time = datetime.fromisoformat(meal_ts).replace(tzinfo=timezone.utc)

    # Baseline: 15 min before meal
    baseline_start = meal_time - timedelta(minutes=15)
    baseline_readings = get_glucose_in_window(baseline_start, meal_time)
    if not baseline_readings:
        return None
    baseline = statistics.median(r["value_mgdl"] for r in baseline_readings)

    # Peak window: 15–120 min after meal
    post_start = meal_time + timedelta(minutes=15)
    post_end = meal_time + timedelta(minutes=120)
    post_readings = get_glucose_in_window(post_start, post_end)
    if not post_readings:
        return None

    peak_reading = max(post_readings, key=lambda r: r["value_mgdl"])
    peak_time = datetime.fromisoformat(peak_reading["timestamp"]).replace(tzinfo=timezone.utc)
    delta = peak_reading["value_mgdl"] - baseline

    return {
        "spike_start_ts": meal_ts,
        "spike_peak_ts": peak_reading["timestamp"],
        "baseline_mgdl": baseline,
        "peak_mgdl": peak_reading["value_mgdl"],
        "delta_mgdl": delta,
        "time_to_peak_min": int((peak_time - meal_time).total_seconds() / 60)
    }
```

---

## Entry point (`main.py`)

```python
import asyncio, os
from dotenv import load_dotenv
load_dotenv()

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from glucose_poller import poll_glucose
from telegram_bot import build_bot
from db import init_db

async def main():
    init_db()

    # Start glucose polling scheduler
    scheduler = AsyncIOScheduler()
    scheduler.add_job(poll_glucose, 'interval', minutes=5, id='glucose_poll', misfire_grace_time=60)
    scheduler.start()

    # Run first poll immediately
    poll_glucose()

    # Start Telegram bot (blocking)
    bot = build_bot()
    await bot.run_polling()

if __name__ == "__main__":
    asyncio.run(main())
```

---

## Requirements (`requirements.txt`)

```
pylibrelinkup>=0.8.0
anthropic>=0.25.0
python-telegram-bot[job-queue]>=21.0
APScheduler>=3.10
python-dotenv>=1.0
```

---

## Setup & deployment instructions

### 1. Create the Telegram bot
- Message `@BotFather` on Telegram → `/newbot` → follow prompts → copy the bot token into `.env`.
- Get your personal chat ID: message `@userinfobot` → copy the number into `TELEGRAM_ALLOWED_CHAT_ID`.

### 2. Set up LibreLinkUp

**In the Libre by Abbott app:**
- Go to Connected Apps → LibreLinkUp → enable it.

**Create a second LibreLinkUp account (the "follower"):**
- Use a different email from your main LibreView account.
- In LibreLinkUp, accept the invitation from your main account.
- Put this follower account's credentials in `LLU_EMAIL` / `LLU_PASSWORD`.

**Region note:** For French sensors, set `LLU_REGION=EU`. The `pylibrelinkup` library uses `api.libreview.io` for EU and `api-us.libreview.io` for US. Check the library docs for the exact region config parameter name (it may be a constructor argument or env variable — read `pylibrelinkup` README for current API).

### 3. Install and run

```bash
python -m venv venv
source venv/bin/activate
pip install -r requirements.txt

# Test the poller works before full start
python -c "from glucose_poller import poll_glucose; poll_glucose(); print('OK')"

# Start the system
python main.py
```

### 4. Persistent deployment (Linux)

Create `/etc/systemd/system/glucose-tracker.service`:

```ini
[Unit]
Description=Glucose & Meal Tracker
After=network.target

[Service]
User=YOUR_UNIX_USER
WorkingDirectory=/path/to/glucose_tracker
ExecStart=/path/to/glucose_tracker/venv/bin/python main.py
Restart=always
RestartSec=10
EnvironmentFile=/path/to/glucose_tracker/.env

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl enable glucose-tracker
sudo systemctl start glucose-tracker
sudo journalctl -u glucose-tracker -f  # tail logs
```

---

## Data flow diagram

```
Libre 2 Plus sensor
       │  Bluetooth
       ▼
Libre by Abbott app
       │  internet sync
       ▼
LibreView cloud ──── LibreLinkUp API
                            │
                    poll every 5 min
                            │
                     glucose_poller.py
                            │
                       health.db
                      (SQLite)
                            │
                     correlator.py ◄──────────────────────┐
                                                           │
Telegram (you send photo)                                  │
       │                                                   │
telegram_bot.py                                            │
       │                                                   │
meal_analyzer.py                                           │
(Claude Vision API)                                        │
       │                                                   │
  health.db ──── meals table                               │
       │                                                   │
  90 min later ─────────────────────► spike detection ─────┘
                                             │
                                    Telegram notification
```

---

## Tracker web widget integration

The glucose tracker widget built earlier (in Claude.ai) imports LibreView CSVs manually. Once this system is running, you can **additionally** export from `health.db` directly:

```python
# Export last 14 days to CSV for import into the web tracker
import sqlite3, csv
con = sqlite3.connect("health.db")
rows = con.execute(
    "SELECT timestamp, value_mgdl FROM glucose_readings "
    "WHERE timestamp > datetime('now', '-14 days') ORDER BY timestamp"
).fetchall()
with open("export.csv", "w", newline="") as f:
    w = csv.writer(f)
    w.writerow(["timestamp", "glucose_mg_dl"])
    w.writerows(rows)
```

---

## Known limitations & caveats

| Issue | Detail |
|---|---|
| LibreLinkUp API is unofficial | Abbott can change or block it without notice. Monitor `pylibrelinkup` GitHub for updates. |
| EU region endpoint | Confirm the correct EU API endpoint in the `pylibrelinkup` docs. As of v0.8, it auto-selects based on account region. |
| Two-account setup | LibreLinkUp requires the sensor-user to invite a follower. You will be both. Use two different emails. |
| Photo accuracy | Claude Vision is 80–90% accurate for common foods. Mixed dishes and soups have higher uncertainty — the `confidence` field flags this. |
| Spike attribution | The correlator uses a simple 15–120 min window. Multiple meals close together may cause misattribution. |
| SQLite concurrency | Single-process, single file — fine for personal use. Do not add multiple writers. |

---

*Generated for OpenClaw implementation. All credentials must be provided by the user via `.env`. Do not hardcode secrets.*
