# Glucose & Meal Tracker

CGM glucose monitoring + AI meal analysis via Telegram.

Polls **LibreLinkUp** for continuous glucose data, analyzes food photos with **Gemini Flash** vision, and correlates meals with post-meal glucose spikes — all through a Telegram bot interface.

## How it works

1. **Glucose polling** — Fetches readings from LibreLinkUp every 5 minutes via `pylibrelinkup`
2. **Meal logging** — Send a food photo to the Telegram bot; Gemini Flash returns structured nutrition data (calories, macros, glycemic index)
3. **Spike detection** — 90 minutes after each meal, compares post-meal glucose peak against pre-meal baseline and alerts if the spike exceeds the threshold

## Bot commands

| Command | Description |
|---------|-------------|
| *(photo)* | Analyze a food photo and log the meal |
| `/stats` | Today's summary: meals, calories, carbs, time in range |
| `/last` | Last 5 glucose readings |
| `/spikes` | Top 5 meal-spike correlations |
| `/report` | 7-day summary report |

## Stack

- Python 3.12
- [python-telegram-bot](https://github.com/python-telegram-bot/python-telegram-bot) — async Telegram bot framework
- [pylibrelinkup](https://github.com/robconnolly/pylibrelinkup) — LibreLinkUp API client
- [Gemini Flash](https://ai.google.dev/) — vision model for food photo analysis
- SQLite with WAL mode — local storage
- APScheduler — background glucose polling

## Setup

```bash
git clone https://github.com/mister-bernard/glucose-tracker.git
cd glucose-tracker

python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt

cp .env.example .env
# Edit .env with your credentials

python main.py
```

### Required credentials

- **Telegram bot token** — create via [@BotFather](https://t.me/BotFather)
- **Telegram chat ID** — your personal chat ID (the bot only responds to this ID)
- **Gemini API key** — from [Google AI Studio](https://aistudio.google.com/)
- **LibreLinkUp account** *(optional)* — a follower account connected to the sensor user's LibreLink app

### Systemd service (optional)

Edit `glucose-tracker.service` to match your paths, then:

```bash
cp glucose-tracker.service ~/.config/systemd/user/
systemctl --user enable --now glucose-tracker
```

## Configuration

All configuration is via environment variables (see `.env.example`):

| Variable | Required | Description |
|----------|----------|-------------|
| `TELEGRAM_BOT_TOKEN` | Yes | Bot token from BotFather |
| `TELEGRAM_ALLOWED_CHAT_ID` | Yes | Your Telegram chat ID |
| `GEMINI_API_KEY` | Yes | Google Gemini API key |
| `LLU_EMAIL` | No | LibreLinkUp follower email |
| `LLU_PASSWORD` | No | LibreLinkUp follower password |
| `LLU_REGION` | No | LibreLinkUp region (EU, US, FR, DE, etc.) |
| `GLUCOSE_TARGET_LOW` | No | Low target in mg/dL (default: 70) |
| `GLUCOSE_TARGET_HIGH` | No | High target in mg/dL (default: 140) |
| `GLUCOSE_SPIKE_THRESHOLD` | No | Spike alert threshold in mg/dL (default: 40) |

## LibreLinkUp setup

1. In Libre by Abbott app: Connected Apps > LibreLinkUp > enable
2. Create a separate follower account in LibreLinkUp
3. Accept the invitation from your main account
4. Use the follower credentials in `.env`

## License

MIT
