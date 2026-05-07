"""Configuration loaded from environment variables (.env file)."""

import os
from dotenv import load_dotenv

load_dotenv()

# LibreLinkUp (optional — bot starts without these, poller will log warnings)
LLU_EMAIL = os.getenv("LLU_EMAIL", "")
LLU_PASSWORD = os.getenv("LLU_PASSWORD", "")
LLU_REGION = os.getenv("LLU_REGION", "EU")

# Telegram
TELEGRAM_BOT_TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
TELEGRAM_ALLOWED_CHAT_ID = int(os.environ["TELEGRAM_ALLOWED_CHAT_ID"])

# Glucose targets (mg/dL)
GLUCOSE_TARGET_LOW = int(os.getenv("GLUCOSE_TARGET_LOW", "70"))
GLUCOSE_TARGET_HIGH = int(os.getenv("GLUCOSE_TARGET_HIGH", "140"))
GLUCOSE_SPIKE_THRESHOLD = int(os.getenv("GLUCOSE_SPIKE_THRESHOLD", "40"))

# Database
DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "health.db")

# Optional secondary patient — when set, glucose readings from a second patient
# on the same LibreLinkUp account are routed to a separate DB file.
# Useful for couples / families sharing one LLU connection.
SECONDARY_PATIENT_ID = os.getenv("SECONDARY_PATIENT_ID", "").strip()
SECONDARY_PATIENT_NAME = os.getenv("SECONDARY_PATIENT_NAME", "secondary")
SECONDARY_DB_FILE = os.getenv("SECONDARY_DB_FILE", "health-secondary.db")
SECONDARY_DB_PATH = (
    os.path.join(os.path.dirname(os.path.abspath(__file__)), SECONDARY_DB_FILE)
    if SECONDARY_PATIENT_ID else ""
)
PRIMARY_PATIENT_NAME = os.getenv("PRIMARY_PATIENT_NAME", "primary")
