import asyncio
import base64
import json
import logging
import re
from typing import Dict, List, Optional

import requests

from .config import GROK_API_BASE, GROK_API_KEY, GROK_MODEL, OCR_FALLBACK_ENABLED
from .ocr import extract_text, ocr_available


def _extract_json(text: str) -> Optional[Dict]:
    try:
        return json.loads(text)
    except Exception:
        pass

    match = re.search(r"\{.*\}", text, re.DOTALL)
    if match:
        try:
            return json.loads(match.group(0))
        except Exception:
            return None
    return None


def _extract_action_call(text: str) -> Optional[Dict]:
    if not text:
        return None

    stop_match = re.search(r"stop\s*\(\s*['\"]?(.*?)['\"]?\s*\)", text, re.I)
    if stop_match:
        return {"action": "stop", "reason": stop_match.group(1) or "stop"}

    click_match = re.search(r"click\s*\(\s*(-?\d+)\s*,\s*(-?\d+)\s*\)", text, re.I)
    if click_match:
        return {"action": "click", "x": int(click_match.group(1)), "y": int(click_match.group(2))}

    scroll_match = re.search(r"scroll\s*\(\s*(-?\d+)\s*\)", text, re.I)
    if scroll_match:
        return {"action": "scroll", "amount": int(scroll_match.group(1))}

    type_match = re.search(r'type\s*\(\s*["\']?(.*?)["\']?\s*\)', text, re.I)
    if type_match:
        return {"action": "type", "text": type_match.group(1)}

    return None


def _build_grok_payload(image_b64: str) -> Dict:
    return {
        "model": GROK_MODEL,
        "messages": [
            {
                "role": "user",
                "content": [
                    {
                        "type": "text",
                        "text": (
                            "You are a UI operator. Analyze the screenshot and return a single JSON object "
                            "with an action to perform. Allowed actions: click(x,y), type(text), scroll(amount). "
                            "Return ONLY JSON."
                        ),
                    },
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:image/png;base64,{image_b64}"},
                    },
                ],
            }
        ],
        "temperature": 0.2,
    }


def _send_to_grok_sync(image_path: str, logger: logging.Logger) -> Optional[Dict]:
    if not GROK_API_KEY:
        logger.warning("GROK_API_KEY is not set. Returning noop action.")
        return {"action": "noop"}

    with open(image_path, "rb") as f:
        image_b64 = base64.b64encode(f.read()).decode("utf-8")

    url = f"{GROK_API_BASE}/chat/completions"
    headers = {
        "Authorization": f"Bearer {GROK_API_KEY}",
        "Content-Type": "application/json",
    }
    payload = _build_grok_payload(image_b64)

    try:
        resp = requests.post(url, headers=headers, json=payload, timeout=60)
        resp.raise_for_status()
        data = resp.json()
        content = None
        if isinstance(data, dict):
            choices = data.get("choices") or []
            if choices:
                content = choices[0].get("message", {}).get("content")
        if content:
            parsed = _extract_json(content)
            if parsed:
                return parsed
            action_call = _extract_action_call(content)
            if action_call:
                return action_call
        if isinstance(data, dict) and "action" in data:
            return data
        logger.warning("Grok response did not contain parsable JSON.")
        return {"action": "noop"}
    except Exception as exc:
        logger.exception("Grok request failed: %s", exc)
        return {"action": "noop"}


async def send_to_grok(image_path: str, logger: logging.Logger) -> Optional[Dict]:
    return await asyncio.to_thread(_send_to_grok_sync, image_path, logger)


async def _try_dom_action(page) -> Optional[Dict]:
    consent = ["accept", "agree", "ok", "got it", "continue", "next"]
    for label in consent:
        locator = page.get_by_role("button", name=re.compile(label, re.I))
        try:
            if await locator.count() > 0:
                return {"action": "click", "locator": locator}
        except Exception:
            continue

    nav_targets = ["login", "sign in", "log in", "signup", "sign up", "register"]
    for label in nav_targets:
        for role in ["link", "button"]:
            locator = page.get_by_role(role, name=re.compile(label, re.I))
            try:
                if await locator.count() > 0:
                    return {"action": "click", "locator": locator}
            except Exception:
                continue

    field_names = ["email", "phone", "mobile", "username", "user name", "password"]
    for name in field_names:
        locator = page.get_by_placeholder(re.compile(name, re.I))
        try:
            if await locator.count() > 0:
                return {"action": "focus", "locator": locator}
        except Exception:
            continue

    submit = ["submit", "continue", "next", "proceed"]
    for label in submit:
        locator = page.get_by_role("button", name=re.compile(label, re.I))
        try:
            if await locator.count() > 0:
                return {"action": "click", "locator": locator}
        except Exception:
            continue

    return None


async def decide_next_action(page, screenshot_path: str, logger: logging.Logger) -> Dict:
    dom_action = await _try_dom_action(page)
    if dom_action:
        logger.info("DOM action selected.")
        return dom_action

    logger.info("Falling back to vision action.")
    action = await send_to_grok(screenshot_path, logger)
    return action or {"action": "noop"}


def _build_booking_agent_payload(image_b64: str, goal: str, ocr_text: str = "", history: Optional[List[Dict]] = None) -> Dict:
    history = history or []
    compact_history = json.dumps(history[-5:], ensure_ascii=True)
    prompt = (
        "You are controlling a web booking page through a LOCAL executor. "
        "Your task is to progress a Thyrocare booking using only the currently visible viewport. "
        "Return ONLY one JSON object with exactly one next action. "
        "Allowed actions are: "
        "{\"action\":\"click\",\"x\":number,\"y\":number}, "
        "{\"action\":\"scroll\",\"amount\":number}, "
        "{\"action\":\"stop\",\"reason\":string}. "
        "Coordinates are viewport pixel coordinates from the top-left of the screenshot. "
        "Important rules: do not click the wrong test. "
        "If the requested test is visible in the upper, middle, or lower viewport, do NOT scroll. "
        "Prefer clicking the visible 'Add To Cart' nearest the requested test. "
        "If a wrong test is already present in cart and a visible Remove/Delete control is available for it, click that first. "
        "For cart/checkout steps, prefer visible Cart, Basket, Continue, Proceed, Next, Checkout, Book, or Confirm buttons over random clicks. "
        "Only scroll when the requested target or next booking button is not visible in the current viewport. "
        "If the requested test is already added and the patient-details page is visible, return stop. "
        f"Goal: {goal}. "
        f"Recent action history: {compact_history}. "
    )
    if ocr_text:
        prompt += "OCR text from the same viewport follows:\n" + ocr_text[:8000]

    return {
        "model": GROK_MODEL,
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{image_b64}"}},
                ],
            }
        ],
        "temperature": 0.1,
    }


def _plan_booking_action_sync(
    image_path: str,
    goal: str,
    logger: logging.Logger,
    history: Optional[List[Dict]] = None,
) -> Dict:
    if not GROK_API_KEY:
        logger.warning("GROK_API_KEY is not set. Returning noop booking action.")
        return {"action": "noop"}

    with open(image_path, "rb") as f:
        image_b64 = base64.b64encode(f.read()).decode("utf-8")

    ocr_text = ""
    if OCR_FALLBACK_ENABLED and ocr_available():
        ocr_text = extract_text(image_path)

    url = f"{GROK_API_BASE}/chat/completions"
    headers = {
        "Authorization": f"Bearer {GROK_API_KEY}",
        "Content-Type": "application/json",
    }
    payload = _build_booking_agent_payload(image_b64, goal=goal, ocr_text=ocr_text, history=history)

    try:
        resp = requests.post(url, headers=headers, json=payload, timeout=60)
        resp.raise_for_status()
        data = resp.json()
        content = None
        if isinstance(data, dict):
            choices = data.get("choices") or []
            if choices:
                content = choices[0].get("message", {}).get("content")
        if content:
            parsed = _extract_json(content)
            if parsed:
                return parsed
            action_call = _extract_action_call(content)
            if action_call:
                return action_call
        logger.warning("Booking agent Grok response was not parsable.")
    except Exception as exc:
        logger.exception("Booking agent Grok request failed: %s", exc)

    return {"action": "noop"}


async def plan_booking_action(
    image_path: str,
    goal: str,
    logger: logging.Logger,
    history: Optional[List[Dict]] = None,
) -> Dict:
    return await asyncio.to_thread(_plan_booking_action_sync, image_path, goal, logger, history)


def _build_catalog_payload(image_b64: str, ocr_text: str = "") -> Dict:
    prompt = (
        "Analyze this Thyrocare test catalog screenshot and return ONLY JSON in the format "
        "{\"products\": [{\"name\": string, \"mrp_price\": number|null, "
        "\"tests_count\": number|null, \"booked_count\": number|null, "
        "\"incentive\": number|null}]}. "
        "Use only the visible screenshot. Do not invent hidden products."
    )
    if ocr_text:
        prompt += (
            " The OCR text below comes from the same screenshot. Use it to recover missed items and normalize names/prices. "
            "OCR text:\n" + ocr_text[:12000]
        )
    return {
        "model": GROK_MODEL,
        "messages": [
            {
                "role": "user",
                "content": [
                    {
                        "type": "text",
                        "text": prompt,
                    },
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:image/png;base64,{image_b64}"},
                    },
                ],
            }
        ],
        "temperature": 0.1,
    }


def _extract_catalog_sync(image_path: str, logger: logging.Logger) -> List[Dict]:
    if not GROK_API_KEY:
        logger.warning("GROK_API_KEY is not set. Skipping product extraction.")
        return []

    with open(image_path, "rb") as f:
        image_b64 = base64.b64encode(f.read()).decode("utf-8")

    url = f"{GROK_API_BASE}/chat/completions"
    headers = {
        "Authorization": f"Bearer {GROK_API_KEY}",
        "Content-Type": "application/json",
    }
    ocr_text = ""
    if OCR_FALLBACK_ENABLED and ocr_available():
        logger.info("Running OCR fallback before Grok catalog extraction.")
        ocr_text = extract_text(image_path)
    elif OCR_FALLBACK_ENABLED:
        logger.info("OCR fallback requested, but OpenCV/Tesseract is not available.")

    payload = _build_catalog_payload(image_b64, ocr_text=ocr_text)

    try:
        resp = requests.post(url, headers=headers, json=payload, timeout=90)
        resp.raise_for_status()
        data = resp.json()
        content = None
        if isinstance(data, dict):
            choices = data.get("choices") or []
            if choices:
                content = choices[0].get("message", {}).get("content")
        if not content:
            return []

        parsed = _extract_json(content)
        if not isinstance(parsed, dict):
            return []
        products = parsed.get("products") or []
        if not isinstance(products, list):
            return []
        return [item for item in products if isinstance(item, dict)]
    except Exception as exc:
        logger.exception("Grok catalog extraction failed: %s", exc)
        return []


async def extract_products_from_screenshot(image_path: str, logger: logging.Logger) -> List[Dict]:
    return await asyncio.to_thread(_extract_catalog_sync, image_path, logger)


async def extract_ocr_text_from_screenshot(image_path: str) -> str:
    if not ocr_available():
        return ""
    return await asyncio.to_thread(extract_text, image_path)
