"""Analyze meal photos using Google Gemini Flash for vision analysis."""

import base64
import json
import logging
import os
import time

import requests as http_requests

logger = logging.getLogger(__name__)

GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "")
# Primary model + fallbacks in priority order.
# gemini-2.5-flash is preferred but frequently hits 503 under high demand.
GEMINI_MODELS = [
    "gemini-2.5-flash",
    "gemini-2.5-flash-lite",
]
GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"

NUTRITION_PROMPT_BASE = """You are a precise nutrition analyst. Return ONLY valid JSON — no markdown, no explanation, no code fences.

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
- Medium GI: 55-69 (basmati rice, wholemeal bread, couscous)
- High GI: 70+ (white bread, white rice, potatoes, sugary drinks)

If you can see a barcode/UPC, look up the product if you recognize it.
Never return null for numeric fields — use 0 if truly unknown.
Return ONLY the JSON object. No markdown fences, no explanation."""

NUTRITION_PROMPT = """You are a precise nutrition analyst. Analyze this meal photo and return ONLY valid JSON — no markdown, no explanation, no code fences.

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
- Medium GI: 55-69 (basmati rice, wholemeal bread, couscous)
- High GI: 70+ (white bread, white rice, potatoes, sugary drinks)

If you can see a barcode/UPC, look up the product if you recognize it.
If a food is not visible clearly, estimate conservatively. Never return null for numeric fields — use 0 if truly unknown.
Return ONLY the JSON object. No markdown fences, no explanation."""


RETRY_DELAYS = [3, 10]  # delays between retries within a single model


def analyze_meal_photo(image_bytes: bytes, user_note: str = "") -> dict:
    """Send a food photo to Gemini Flash and return structured nutrition data."""
    if not GEMINI_API_KEY:
        raise RuntimeError("GEMINI_API_KEY not set")

    b64 = base64.standard_b64encode(image_bytes).decode("utf-8")

    prompt = NUTRITION_PROMPT
    if user_note:
        prompt += f"\n\nUser note about this meal: {user_note}"

    payload = {
        "contents": [{
            "parts": [
                {"inline_data": {"mime_type": "image/jpeg", "data": b64}},
                {"text": prompt},
            ]
        }],
        "generationConfig": {
            "temperature": 0.2,
            "maxOutputTokens": 4096,
            "responseMimeType": "application/json",
        },
    }

    raw = None
    last_exc = None

    for model in GEMINI_MODELS:
        url = GEMINI_BASE_URL.format(model=model)
        model_succeeded = False
        for attempt in range(1 + len(RETRY_DELAYS)):
            try:
                logger.info("Sending meal photo to %s (attempt %d)", model, attempt + 1)
                resp = http_requests.post(
                    url,
                    params={"key": GEMINI_API_KEY},
                    json=payload,
                    timeout=45,
                )

                if resp.status_code == 503:
                    # Model overloaded — try fallback after brief wait
                    raise RuntimeError(f"API error {resp.status_code}: {resp.text[:200]}")
                if resp.status_code == 429:
                    raise RuntimeError(f"Rate limited: {resp.status_code}")
                if resp.status_code >= 400:
                    raise RuntimeError(f"API error {resp.status_code}: {resp.text[:200]}")

                data = resp.json()
                raw = data["candidates"][0]["content"]["parts"][0]["text"].strip()
                model_succeeded = True
                break

            except Exception as e:
                last_exc = e
                is_last_attempt = attempt >= len(RETRY_DELAYS)
                is_overloaded = "503" in str(e) or "UNAVAILABLE" in str(e)

                if is_last_attempt or is_overloaded:
                    logger.warning("Model %s failed (attempt %d): %s — %s",
                                   model, attempt + 1, e,
                                   "trying next model" if model != GEMINI_MODELS[-1] else "no more fallbacks")
                    break  # try next model
                else:
                    delay = RETRY_DELAYS[attempt]
                    logger.warning("Attempt %d/%d failed: %s, retrying in %ds",
                                   attempt + 1, 1 + len(RETRY_DELAYS), e, delay)
                    time.sleep(delay)

        if model_succeeded:
            break

    if raw is None:
        logger.error("All models failed. Last error: %s", last_exc)
        raise RuntimeError(f"All Gemini models failed: {last_exc}")

    # Strip any accidental markdown fences
    if raw.startswith("```"):
        raw = raw.split("```")[1]
        if raw.startswith("json"):
            raw = raw[4:]
        raw = raw.strip()

    result = json.loads(raw)
    logger.info("Meal analysis complete: %s (confidence: %s)",
                result.get("description", "unknown"), result.get("confidence", "?"))
    return result


def _call_gemini_text(prompt: str) -> str:
    """Call Gemini with a text-only prompt. Uses the same model fallback chain."""
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {
            "temperature": 0.2,
            "maxOutputTokens": 4096,
            "responseMimeType": "application/json",
        },
    }

    last_exc = None
    for model in GEMINI_MODELS:
        url = GEMINI_BASE_URL.format(model=model)
        for attempt in range(1 + len(RETRY_DELAYS)):
            try:
                resp = http_requests.post(
                    url,
                    params={"key": GEMINI_API_KEY},
                    json=payload,
                    timeout=30,
                )
                if resp.status_code == 503:
                    raise RuntimeError(f"503 UNAVAILABLE")
                if resp.status_code >= 400:
                    raise RuntimeError(f"API error {resp.status_code}: {resp.text[:200]}")
                data = resp.json()
                return data["candidates"][0]["content"]["parts"][0]["text"].strip()
            except Exception as e:
                last_exc = e
                is_overloaded = "503" in str(e) or "UNAVAILABLE" in str(e)
                if attempt >= len(RETRY_DELAYS) or is_overloaded:
                    logger.warning("Model %s failed: %s", model, e)
                    break
                time.sleep(RETRY_DELAYS[attempt])

    raise RuntimeError(f"All Gemini models failed: {last_exc}")


def analyze_meal_text(description: str) -> dict:
    """Parse a free-text meal description into structured nutrition data.

    Works like analyze_meal_photo but takes a natural-language string instead
    of an image. The user can say anything — ingredient list, restaurant order,
    rough estimate — and this will do its best to quantify it.
    """
    if not GEMINI_API_KEY:
        raise RuntimeError("GEMINI_API_KEY not set")

    prompt = (
        NUTRITION_PROMPT_BASE
        + "\n\nThe user has described their meal in text. "
        "Estimate portions where not specified — use typical serving sizes. "
        "Confidence should be 'medium' unless the description is very precise.\n\n"
        f"Meal description: {description}"
    )

    raw = _call_gemini_text(prompt)

    # Strip accidental markdown fences
    if raw.startswith("```"):
        raw = raw.split("```")[1]
        if raw.startswith("json"):
            raw = raw[4:]
        raw = raw.strip()

    result = json.loads(raw)
    logger.info("Text meal analysis complete: %s (confidence: %s)",
                result.get("description", "unknown"), result.get("confidence", "?"))
    return result
