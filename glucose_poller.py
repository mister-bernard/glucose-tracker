"""Poll LibreLinkUp every 5 minutes and insert readings into the database."""

import json
import logging
from datetime import timezone

from pylibrelinkup import PyLibreLinkUp, APIUrl

from config import (
    LLU_EMAIL, LLU_PASSWORD, LLU_REGION,
    SECONDARY_PATIENT_ID, SECONDARY_PATIENT_NAME, SECONDARY_DB_PATH,
    PRIMARY_PATIENT_NAME,
)
from db import insert_glucose_reading

logger = logging.getLogger(__name__)


def poll_glucose():
    """Fetch glucose readings from LibreLinkUp and store them."""
    if not LLU_EMAIL or not LLU_PASSWORD:
        logger.debug("LibreLinkUp credentials not configured — skipping poll")
        return
    try:
        # Map region string to APIUrl enum (FR, EU, US, DE, etc.)
        region_map = {e.name: e for e in APIUrl}
        api_url = region_map.get(LLU_REGION.upper(), APIUrl.EU)
        client = PyLibreLinkUp(email=LLU_EMAIL, password=LLU_PASSWORD, api_url=api_url)
        logger.info("Using LibreLinkUp API: %s (%s)", api_url.name, api_url.value)
        client.authenticate()

        patients = client.get_patients()
        if not patients:
            logger.warning("No patients found. Check LibreLinkUp connection.")
            return

        for patient in patients:
            pid = str(patient.patient_id)
            is_secondary = bool(SECONDARY_PATIENT_ID) and pid == SECONDARY_PATIENT_ID
            db_path = SECONDARY_DB_PATH if is_secondary else None
            label = SECONDARY_PATIENT_NAME if is_secondary else PRIMARY_PATIENT_NAME
            logger.debug("Polling patient %s (%s) → %s", pid, label, db_path or "health.db")

            latest = client.latest(patient_identifier=patient)
            graph = client.graph(patient_identifier=patient)

            readings_to_insert = []
            if graph:
                readings_to_insert.extend(graph)
            if latest:
                readings_to_insert.append(latest)

            inserted = 0
            for reading in readings_to_insert:
                ts = reading.timestamp.astimezone(timezone.utc).isoformat()
                trend = str(reading.trend) if hasattr(reading, "trend") else None
                raw = json.dumps(reading.__dict__, default=str)
                result = insert_glucose_reading(
                    timestamp=ts,
                    value_mgdl=reading.value,
                    trend=trend,
                    sensor_id=pid,
                    raw_json=raw,
                    db_path=db_path,
                )
                if result is not None:
                    inserted += 1

            if inserted:
                logger.info("Inserted %d new readings for %s", inserted, label)
            else:
                logger.debug("No new readings for %s", label)

    except Exception:
        logger.exception("Glucose polling failed")
