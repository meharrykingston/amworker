import asyncio
import json
import logging
import os
import random
import time
from datetime import datetime
from urllib.parse import urlparse

from playwright.async_api import async_playwright

from .config import (
    ACTION_DELAY_MAX,
    ACTION_DELAY_MIN,
    BOOKING_BOOKNOW_URL,
    BOOKING_MODE,
    BOOKING_CONTINUE_TO_DETAILS,
    BOOKING_PATIENT_ADDRESS,
    BOOKING_PATIENT_AGE,
    BOOKING_PATIENT_EMAIL,
    BOOKING_PATIENT_GENDER,
    BOOKING_PATIENT_HOUSE,
    BOOKING_PATIENT_LANDMARK,
    BOOKING_PATIENT_MOBILE,
    BOOKING_PATIENT_NAME,
    BOOKING_PATIENT_PINCODE,
    BOOKING_STOP_BEFORE_DETAILS,
    BOOKING_TARGET_TEST,
    BOOKING_VISIBLE_BOX_INDEX,
    CAPTURE_PRODUCT_SCREENSHOT,
    EXTRACT_PRODUCTS_FROM_DOM,
    EXTRACT_PRODUCTS_WITH_GROK,
    FAST_BOOKING_MODE,
    FIELD_CLEAR_DELAY_MAX,
    FIELD_CLEAR_DELAY_MIN,
    FIELD_PRE_CLICK_DELAY_MAX,
    FIELD_PRE_CLICK_DELAY_MIN,
    LOG_PATH,
    LOGIN_PASSWORD,
    LOGIN_USERNAME,
    LOGIN_USE_PASSWORD,
    LOGIN_MAX_ATTEMPTS,
    LOGIN_RETRY_REFRESH,
    MAX_STEPS,
    POST_LOGIN_SETTLE_SECONDS,
    PRODUCT_LIST_URL,
    PRODUCT_SCREENSHOT_SETTLE_SECONDS,
    PRODUCT_WAIT_SELECTOR,
    SCRAPE_PRODUCTS,
    SESSIONS_PATH,
    STORAGE_STATE_PATH,
    TARGET_URL,
)
from .booking import (
    add_requested_test_to_cart,
    add_visible_box_to_cart,
    agent_cleanup_cart_for_target,
    agent_continue_booking_flow,
    open_booknow_and_prepare_booking,
    open_booknow_and_validate_cart,
    fill_booking_form,
    prompt_booking_details,
)
from .db import is_mongo_ready, load_all_product_keys, save_products
from .human_typing import human_type
from .memory import Memory
from .ocr import ocr_available
from .planner import extract_ocr_text_from_screenshot, extract_products_from_screenshot
from .scraper import extract_products_by_scrolling_dom, scrape_products, wait_for_products
from .vision import capture_scrolled_screenshots


def _setup_logger() -> logging.Logger:
    os.makedirs(LOG_PATH, exist_ok=True)
    ts = datetime.utcnow().strftime("%Y%m%d_%H%M%S")
    log_file = os.path.join(LOG_PATH, f"run_{ts}.log")

    logger = logging.getLogger("thyrocare_worker")
    logger.setLevel(logging.INFO)
    logger.handlers.clear()

    handler = logging.FileHandler(log_file)
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    logger.addHandler(handler)

    console = logging.StreamHandler()
    console.setFormatter(logging.Formatter("%(levelname)s %(message)s"))
    logger.addHandler(console)

    return logger


def _write_products_snapshot(products, session_dir: str, logger: logging.Logger):
    output_path = os.path.join(session_dir, "products.json")
    try:
        with open(output_path, "w", encoding="utf-8") as f:
            json.dump(products, f, ensure_ascii=True, indent=2)
        logger.info("Saved scraped products locally to %s", output_path)
    except Exception as exc:
        logger.exception("Failed to write local product snapshot: %s", exc)


def _write_ocr_snapshot(chunks, session_dir: str, logger: logging.Logger):
    output_path = os.path.join(session_dir, "products_ocr.txt")
    try:
        with open(output_path, "w", encoding="utf-8") as f:
            for index, text in enumerate(chunks, start=1):
                f.write(f"===== SEGMENT {index} =====\n")
                f.write((text or "").strip())
                f.write("\n\n")
        logger.info("Saved OCR text snapshot to %s", output_path)
    except Exception as exc:
        logger.exception("Failed to write OCR text snapshot: %s", exc)


def _write_ocr_json(chunks, session_dir: str, logger: logging.Logger):
    output_path = os.path.join(session_dir, "products_ocr.json")
    try:
        records = [{"segment": index + 1, "text": text} for index, text in enumerate(chunks)]
        with open(output_path, "w", encoding="utf-8") as f:
            json.dump(records, f, ensure_ascii=True, indent=2)
        logger.info("Saved OCR JSON snapshot to %s", output_path)
    except Exception as exc:
        logger.exception("Failed to write OCR JSON snapshot: %s", exc)


def _enrich_products(products, source_url: str):
    enriched = []
    for product in products:
        item = dict(product)
        mrp_value = None
        raw_mrp = item.get("mrp_price")
        try:
            if raw_mrp is not None:
                mrp_value = float(raw_mrp)
        except Exception:
            mrp_value = None

        item["mrp_price"] = mrp_value
        item["selling_price"] = round(mrp_value * 1.10, 2) if mrp_value is not None else None
        item["currency"] = "INR" if mrp_value is not None else None
        item["source_url"] = source_url
        enriched.append(item)
    return enriched


def _merge_products(products):
    merged = []
    seen = set()
    for product in products:
        name = (product.get("name") or "").strip().lower()
        mrp = product.get("mrp_price")
        key = (name, mrp)
        if not name:
            continue
        if key in seen:
            continue
        seen.add(key)
        merged.append(product)
    return merged


async def _capture_product_catalog_screenshot(page, session_dir: str, logger: logging.Logger):
    if PRODUCT_LIST_URL:
        await page.goto(PRODUCT_LIST_URL, wait_until="domcontentloaded")
    if PRODUCT_WAIT_SELECTOR:
        try:
            await page.locator(PRODUCT_WAIT_SELECTOR).first.wait_for(state="visible", timeout=15000)
        except Exception:
            logger.warning("Primary product wait selector did not appear in time; falling back to looser readiness checks.")
            await page.wait_for_load_state("networkidle", timeout=15000)
            fallback_selectors = [
                "text=Add To Cart",
                "text=Remove",
                "text=Incentive",
                "text=booked",
            ]
            for selector in fallback_selectors:
                try:
                    await page.locator(selector).first.wait_for(state="visible", timeout=4000)
                    break
                except Exception:
                    continue
    else:
        await page.wait_for_load_state("networkidle", timeout=15000)
    await asyncio.sleep(PRODUCT_SCREENSHOT_SETTLE_SECONDS)
    screenshot_path = os.path.join(session_dir, "products_catalog_full.png")
    try:
        await page.screenshot(path=screenshot_path, full_page=True)
    except Exception as exc:
        logger.warning("Full-page screenshot failed (%s); falling back to viewport capture.", exc)
        await page.screenshot(path=screenshot_path, full_page=False)
    logger.info("Saved product catalog screenshot to %s", screenshot_path)
    return screenshot_path


async def _paced_action_pause():
    await asyncio.sleep(random.uniform(ACTION_DELAY_MIN, ACTION_DELAY_MAX))


async def _clear_and_type(locator, value: str):
    await asyncio.sleep(random.uniform(FIELD_PRE_CLICK_DELAY_MIN, FIELD_PRE_CLICK_DELAY_MAX))
    await locator.click()
    await asyncio.sleep(random.uniform(FIELD_CLEAR_DELAY_MIN, FIELD_CLEAR_DELAY_MAX))
    await locator.press("Control+A")
    await asyncio.sleep(random.uniform(0.03, 0.12))
    await locator.press("Backspace")
    await asyncio.sleep(random.uniform(FIELD_CLEAR_DELAY_MIN, FIELD_CLEAR_DELAY_MAX))
    await human_type(locator.page, value)


async def _field_value(locator) -> str:
    value = await locator.input_value()
    return (value or "").strip()


async def _type_until_matches(locator, expected_value: str, logger: logging.Logger, field_name: str):
    for attempt in range(1, 4):
        await _clear_and_type(locator, expected_value)
        actual_value = await _field_value(locator)
        if actual_value == expected_value:
            return True
        logger.warning(
            "%s field mismatch after attempt %s. Expected length=%s, actual length=%s",
            field_name,
            attempt,
            len(expected_value),
            len(actual_value),
        )
        await _paced_action_pause()
    return False


async def _login_form_visible(page) -> bool:
    try:
        username = page.locator("#username")
        return await username.count() > 0 and await username.first.is_visible()
    except Exception:
        return False


async def _attempt_configured_login(page, logger: logging.Logger):
    if not LOGIN_USERNAME:
        logger.info("LOGIN_USERNAME not set. Skipping configured login bootstrap.")
        return False

    host = (urlparse(page.url).hostname or "").lower()
    if "client.thyrocare.com" not in host:
        logger.info("Configured login bootstrap skipped for host: %s", host)
        return False

    for login_attempt in range(1, LOGIN_MAX_ATTEMPTS + 1):
        try:
            if login_attempt > 1 and LOGIN_RETRY_REFRESH:
                logger.info("Login retry %s/%s: refreshing page and trying again.", login_attempt, LOGIN_MAX_ATTEMPTS)
                await page.reload(wait_until="domcontentloaded")
                await page.wait_for_load_state("networkidle", timeout=10000)
                await _paced_action_pause()

            username = page.locator("#username")
            await username.wait_for(state="visible", timeout=10000)
            username_ok = await _type_until_matches(username, LOGIN_USERNAME, logger, "username")
            await _paced_action_pause()
            if not username_ok:
                logger.warning("Username field could not be entered correctly.")
                continue

            if LOGIN_USE_PASSWORD:
                password_toggle = page.locator("#log")
                if await password_toggle.count() > 0 and not await password_toggle.is_checked():
                    await password_toggle.check()
                    await _paced_action_pause()

                password = page.locator("#password")
                await password.wait_for(state="visible", timeout=5000)

                if not LOGIN_PASSWORD:
                    logger.warning("LOGIN_USE_PASSWORD is enabled but LOGIN_PASSWORD is empty.")
                    return False

                password_ok = await _type_until_matches(password, LOGIN_PASSWORD, logger, "password")
                await _paced_action_pause()
                if not password_ok:
                    logger.warning("Password field could not be entered correctly.")
                    continue

            submit = page.locator(".thyro-sign-btn")
            await submit.click()
            await page.wait_for_load_state("networkidle", timeout=10000)
            await asyncio.sleep(POST_LOGIN_SETTLE_SECONDS)

            if await _login_form_visible(page):
                logger.warning("Login form still visible after submit; retrying.")
                continue

            logger.info("Configured login form submitted.")
            return True
        except Exception as exc:
            logger.exception("Configured login bootstrap attempt %s failed: %s", login_attempt, exc)

    logger.warning("Configured login bootstrap exhausted all attempts.")
    return False


async def _create_page(browser_type, logger: logging.Logger):
    os.makedirs(os.path.dirname(STORAGE_STATE_PATH), exist_ok=True)
    browser = await browser_type.launch(headless=False)
    context_kwargs = {}
    if os.path.exists(STORAGE_STATE_PATH):
        context_kwargs["storage_state"] = STORAGE_STATE_PATH
        logger.info("Loading persisted session state from %s", STORAGE_STATE_PATH)
    context = await browser.new_context(**context_kwargs)
    page = await context.new_page()
    return browser, context, page


async def operator_loop():
    logger = _setup_logger()
    started_at = time.perf_counter()
    memory = Memory()
    os.makedirs(SESSIONS_PATH, exist_ok=True)
    session_id = datetime.utcnow().strftime("%Y%m%d_%H%M%S")
    session_dir = os.path.join(SESSIONS_PATH, session_id)
    os.makedirs(session_dir, exist_ok=True)
    actions_path = os.path.join(session_dir, "actions.jsonl")

    async with async_playwright() as p:
        browser, context, page = await _create_page(p.chromium, logger)
        try:
            cart_page = None
            await page.goto(TARGET_URL, wait_until="domcontentloaded")
            if not await memory.detect_login_success(page):
                await _attempt_configured_login(page, logger)
            else:
                logger.info("Reused persisted authenticated session.")
            if not await memory.detect_login_success(page):
                logger.warning("Authenticated session was not confirmed after login attempt.")
            else:
                logger.info("Login success detected. Proceeding directly to product catalog.")
                await context.storage_state(path=STORAGE_STATE_PATH)

            fast_booking_run = bool(FAST_BOOKING_MODE and BOOKING_MODE == "interactive" and BOOKING_TARGET_TEST)

            extracted_products = []
            screenshot_path = None
            if CAPTURE_PRODUCT_SCREENSHOT and not fast_booking_run:
                screenshot_path = await _capture_product_catalog_screenshot(page, session_dir, logger)
            elif fast_booking_run:
                logger.info("Fast booking mode enabled; skipping initial product catalog screenshot.")

            if EXTRACT_PRODUCTS_FROM_DOM:
                await wait_for_products(page)
                extracted_products = await extract_products_by_scrolling_dom(page, logger)

                if extracted_products:
                    _write_products_snapshot(extracted_products, session_dir, logger)
                    if is_mongo_ready():
                        saved = await asyncio.to_thread(save_products, extracted_products)
                        if saved:
                            logger.info("Saved %s live DOM products to MongoDB.", saved)
                        else:
                            logger.warning("MongoDB save skipped or no live DOM rows were written.")
            else:
                logger.info("Live DOM product extraction is disabled; using screen/OCR layer instead.")

            if (not extracted_products or len(extracted_products) < 5) and screenshot_path and EXTRACT_PRODUCTS_WITH_GROK:
                logger.info("Live DOM extraction was limited, falling back to OCR/Grok segment extraction.")
                segment_paths = await capture_scrolled_screenshots(page, prefix="products_segment", session_dir=session_dir)
                all_extracted = []
                ocr_chunks = []

                if not segment_paths:
                    logger.info("No product segments captured; falling back to full screenshot extraction.")
                    segment_paths = [screenshot_path]

                for index, segment_path in enumerate(segment_paths, start=1):
                    ocr_text = await extract_ocr_text_from_screenshot(segment_path)
                    if ocr_text:
                        ocr_chunks.append(ocr_text)
                    logger.info("Sending product segment %s/%s to Grok.", index, len(segment_paths))
                    products = await extract_products_from_screenshot(segment_path, logger)
                    all_extracted.extend(products)

                if ocr_chunks:
                    _write_ocr_snapshot(ocr_chunks, session_dir, logger)
                    _write_ocr_json(ocr_chunks, session_dir, logger)

                extracted_products = _merge_products(_enrich_products(all_extracted, page.url))
                _write_products_snapshot(extracted_products, session_dir, logger)
                if is_mongo_ready():
                    saved = await asyncio.to_thread(save_products, extracted_products)
                    if saved:
                        logger.info("Saved %s fallback-extracted products to MongoDB.", saved)
                    else:
                        logger.warning("MongoDB save skipped or no fallback rows were written.")

            # Skip the heavy catalog OCR pass during fast booking-focused runs.
            if ocr_available() and not fast_booking_run:
                ocr_sources = []
                if screenshot_path:
                    ocr_sources.append(screenshot_path)
                segment_paths = await capture_scrolled_screenshots(page, prefix="products_segment_ocr", session_dir=session_dir)
                ocr_sources.extend(segment_paths)

                plain_ocr_chunks = []
                for ocr_source in ocr_sources:
                    text = await extract_ocr_text_from_screenshot(ocr_source)
                    if text:
                        plain_ocr_chunks.append(text)
                if plain_ocr_chunks:
                    _write_ocr_snapshot(plain_ocr_chunks, session_dir, logger)
                    _write_ocr_json(plain_ocr_chunks, session_dir, logger)
            elif fast_booking_run:
                logger.info("Fast booking mode enabled; skipping bulk catalog OCR snapshot pass.")

            if SCRAPE_PRODUCTS:
                logger.info("Starting post-login product scrape.")
                try:
                    existing_keys = await asyncio.to_thread(load_all_product_keys)
                except Exception as exc:
                    logger.warning("Could not load MongoDB checkpoint keys: %s", exc)
                    existing_keys = set()
                products = await scrape_products(page, logger, existing_keys=existing_keys)
                _write_products_snapshot(products, session_dir, logger)
                if is_mongo_ready():
                    try:
                        saved = await asyncio.to_thread(save_products, products)
                        if saved:
                            logger.info("Saved %s products to MongoDB.", saved)
                        else:
                            logger.warning("MongoDB save skipped or no rows were written.")
                    except Exception as exc:
                        logger.warning("MongoDB save failed: %s", exc)
                else:
                    logger.warning("MongoDB is not configured or pymongo is unavailable. Skipping DB save.")

            if BOOKING_MODE == "interactive":
                details = None
                if any(
                    [
                        BOOKING_PATIENT_NAME,
                        BOOKING_PATIENT_MOBILE,
                        BOOKING_PATIENT_AGE,
                        BOOKING_PATIENT_GENDER,
                        BOOKING_PATIENT_EMAIL,
                        BOOKING_PATIENT_HOUSE,
                        BOOKING_PATIENT_ADDRESS,
                        BOOKING_PATIENT_LANDMARK,
                        BOOKING_PATIENT_PINCODE,
                    ]
                ):
                    details = {
                        "patient_name": BOOKING_PATIENT_NAME,
                        "patient_mobile": BOOKING_PATIENT_MOBILE,
                        "patient_age": BOOKING_PATIENT_AGE,
                        "patient_gender": BOOKING_PATIENT_GENDER,
                        "patient_email": BOOKING_PATIENT_EMAIL,
                        "patient_house": BOOKING_PATIENT_HOUSE,
                        "patient_address": BOOKING_PATIENT_ADDRESS,
                        "patient_landmark": BOOKING_PATIENT_LANDMARK,
                        "patient_pincode": BOOKING_PATIENT_PINCODE,
                    }
                requested_test = BOOKING_TARGET_TEST
                if BOOKING_VISIBLE_BOX_INDEX > 0:
                    added = await add_visible_box_to_cart(page, BOOKING_VISIBLE_BOX_INDEX, logger, session_dir=session_dir)
                    if added and BOOKING_STOP_BEFORE_DETAILS:
                        logger.info("Stopped after Add To Cart for visible box %s.", BOOKING_VISIBLE_BOX_INDEX)
                    elif added and details:
                        await fill_booking_form(page, details, logger)
                elif requested_test:
                    logger.info("Using configured booking target test: %s", requested_test)
                    added = await add_requested_test_to_cart(page, requested_test, logger, session_dir=session_dir)
                    if added and BOOKING_CONTINUE_TO_DETAILS and details:
                        if cart_page is None:
                            cart_page = await context.new_page()
                            logger.info("Opened BookNow cart page in a second tab after cart add was confirmed.")
                        prepared = await open_booknow_and_prepare_booking(page, requested_test, details, logger, cart_page=cart_page)
                        if prepared:
                            logger.info("Prepared BookNow page with requested test and filled patient information.")
                        else:
                            cart_ok = await open_booknow_and_validate_cart(page, requested_test, logger, cart_page=cart_page)
                            if not cart_ok:
                                logger.warning("Cart verification failed in the cart tab; stopping instead of reopening pages repeatedly.")
                                await context.storage_state(path=STORAGE_STATE_PATH)
                                await browser.close()
                                return
                            continued = await agent_continue_booking_flow(cart_page, requested_test, logger, session_dir=session_dir)
                            if continued and details:
                                await fill_booking_form(cart_page, details, logger)
                                logger.info("Filled booking details from configured patient information.")
                            elif continued:
                                logger.info("Booking flow continued until patient-details stage became visible.")
                            elif BOOKING_STOP_BEFORE_DETAILS:
                                logger.info("Booking flow did not reach patient-details stage; stopping safely.")
                    elif added and BOOKING_CONTINUE_TO_DETAILS:
                        if cart_page is None:
                            cart_page = await context.new_page()
                            logger.info("Opened BookNow cart page in a second tab after cart add was confirmed.")
                        cart_ok = await open_booknow_and_validate_cart(page, requested_test, logger, cart_page=cart_page)
                        if not cart_ok:
                            logger.warning("Cart verification failed in the cart tab; stopping instead of reopening pages repeatedly.")
                            await context.storage_state(path=STORAGE_STATE_PATH)
                            await browser.close()
                            return
                        continued = await agent_continue_booking_flow(cart_page, requested_test, logger, session_dir=session_dir)
                        if continued and details:
                            await fill_booking_form(cart_page, details, logger)
                            logger.info("Filled booking details from configured patient information.")
                        elif continued:
                            logger.info("Booking flow continued until patient-details stage became visible.")
                        elif BOOKING_STOP_BEFORE_DETAILS:
                            logger.info("Booking flow did not reach patient-details stage; stopping safely.")
                    elif added and BOOKING_STOP_BEFORE_DETAILS:
                        logger.info("Stopped after Add To Cart. Waiting before patient-details entry by configuration.")
                    elif added and details:
                        await fill_booking_form(page, details, logger)
                else:
                    details = await prompt_booking_details()
                    if details:
                        requested_test = details["requested_test"]
                        added = await add_requested_test_to_cart(page, requested_test, logger, session_dir=session_dir)
                        if added and BOOKING_CONTINUE_TO_DETAILS and details:
                            if cart_page is None:
                                cart_page = await context.new_page()
                                logger.info("Opened BookNow cart page in a second tab after cart add was confirmed.")
                            prepared = await open_booknow_and_prepare_booking(page, requested_test, details, logger, cart_page=cart_page)
                            if prepared:
                                logger.info("Prepared BookNow page with requested test and filled patient information.")
                            else:
                                cart_ok = await open_booknow_and_validate_cart(page, requested_test, logger, cart_page=cart_page)
                                if not cart_ok:
                                    logger.warning("Cart verification failed in the cart tab; stopping instead of reopening pages repeatedly.")
                                    await context.storage_state(path=STORAGE_STATE_PATH)
                                    await browser.close()
                                    return
                                continued = await agent_continue_booking_flow(cart_page, requested_test, logger, session_dir=session_dir)
                                if continued and details:
                                    await fill_booking_form(cart_page, details, logger)
                                    logger.info("Filled booking details from configured patient information.")
                                elif continued:
                                    logger.info("Booking flow continued until patient-details stage became visible.")
                                elif BOOKING_STOP_BEFORE_DETAILS:
                                    logger.info("Booking flow did not reach patient-details stage; stopping safely.")
                        elif added and BOOKING_CONTINUE_TO_DETAILS:
                            if cart_page is None:
                                cart_page = await context.new_page()
                                logger.info("Opened BookNow cart page in a second tab after cart add was confirmed.")
                            cart_ok = await open_booknow_and_validate_cart(page, requested_test, logger, cart_page=cart_page)
                            if not cart_ok:
                                await agent_cleanup_cart_for_target(cart_page, requested_test, logger, session_dir=session_dir)
                            continued = await agent_continue_booking_flow(cart_page, requested_test, logger, session_dir=session_dir)
                            if continued and details:
                                await fill_booking_form(cart_page, details, logger)
                                logger.info("Filled booking details from configured patient information.")
                            elif continued:
                                logger.info("Booking flow continued until patient-details stage became visible.")
                            elif BOOKING_STOP_BEFORE_DETAILS:
                                logger.info("Booking flow did not reach patient-details stage; stopping safely.")
                        elif added and BOOKING_STOP_BEFORE_DETAILS:
                            logger.info("Stopped after Add To Cart. Waiting before patient-details entry by configuration.")
                        elif added and details:
                            await fill_booking_form(page, details, logger)

                await context.storage_state(path=STORAGE_STATE_PATH)
                if BOOKING_MODE == "interactive" and BOOKING_CONTINUE_TO_DETAILS:
                    logger.info("Booking run finished. Keeping browser open briefly before shutdown.")
                    await asyncio.sleep(5)
                await browser.close()
        finally:
            elapsed = time.perf_counter() - started_at
            logger.info("Automation duration: %.2f seconds", elapsed)


def main():
    asyncio.run(operator_loop())


if __name__ == "__main__":
    main()
