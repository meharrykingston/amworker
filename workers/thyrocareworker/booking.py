import asyncio
import json
import logging
import os
import re
from typing import Dict, Optional

from .config import (
    BOOKING_AGENT_MAX_STEPS,
    BOOKING_AGENT_MODE,
    BOOKING_BOOKNOW_URL,
    BOOKING_CONTINUE_TO_DETAILS,
    BOOKING_PROOF_MODE,
    BOOKING_PROOF_PAUSE_SECONDS,
    PRODUCT_ITEM_SELECTOR,
    VISION_FIRST_INTERACTION,
)
from .executor import execute_action
from .human_mouse import human_click, human_move
from .human_typing import human_type
from .ocr import extract_text_boxes, group_boxes_into_lines, ocr_available
from .planner import plan_booking_action
from .vision import capture_viewport_screenshot


def _normalize(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()


KNOWN_BOOK_BUTTON_IDS = {
    "complete urine analysis": "Bookbtn_P251",
}
BOOKING_MYBOOKINGS_URL = "https://client.thyrocare.com/DSAOrderSummary/OrderDTLSummaryDateWise"


def _score_match(query: str, candidate: str) -> int:
    query_tokens = [token for token in _normalize(query).split() if token]
    text = _normalize(candidate)
    return sum(1 for token in query_tokens if token in text)


def _line_score(query: str, line_text: str) -> int:
    return _score_match(query, line_text)


async def _prompt(prompt_text: str) -> str:
    return await asyncio.to_thread(input, prompt_text)


async def _human_click_locator(page, locator) -> bool:
    try:
        await locator.scroll_into_view_if_needed()
        box = await locator.bounding_box()
        if not box:
            await locator.click()
            return True
        x = int(box["x"] + box["width"] / 2)
        y = int(box["y"] + box["height"] / 2)
        await human_click(page, x, y)
        return True
    except Exception:
        try:
            await locator.click()
            return True
        except Exception:
            return False


async def _settle_after_click(page):
    try:
        await page.wait_for_load_state("networkidle", timeout=6000)
    except Exception:
        await asyncio.sleep(1.2)


async def _wait_for_booknow_dom(page, timeout: int = 15000) -> bool:
    deadline = asyncio.get_running_loop().time() + (timeout / 1000)
    selectors = [
        "#CartDiv > table > tbody",
        "#customer_info > div > form",
    ]
    while asyncio.get_running_loop().time() < deadline:
        if "/booking/booknow" in page.url.lower():
            for selector in selectors:
                try:
                    locator = page.locator(selector).first
                    if await locator.count() > 0 and await locator.is_visible():
                        return True
                except Exception:
                    continue
        await asyncio.sleep(0.25)
    return False


async def _booking_progress_detected(page) -> bool:
    selectors = [
        'input[name*="patient" i]',
        'input[id*="patient" i]',
        'input[name*="mobile" i]',
        'input[name*="age" i]',
        'input[name*="gender" i]',
        'select[name*="gender" i]',
        "text=Patient",
        "text=Checkout",
        "text=Cart",
    ]
    for selector in selectors:
        try:
            locator = page.locator(selector)
            if await locator.count() > 0 and await locator.first.is_visible():
                return True
        except Exception:
            continue
    lowered = page.url.lower()
    return any(token in lowered for token in ["cart", "checkout", "book", "patient"])


async def _patient_details_visible(page) -> bool:
    selectors = [
        'input[name*="patient" i]',
        'input[id*="patient" i]',
        'input[name*="mobile" i]',
        'input[name*="age" i]',
        'select[name*="gender" i]',
        "text=Patient Details",
        "text=Patient Name",
    ]
    for selector in selectors:
        try:
            locator = page.locator(selector)
            if await locator.count() > 0 and await locator.first.is_visible():
                return True
        except Exception:
            continue
    lowered = page.url.lower()
    return any(token in lowered for token in ["patient", "checkout", "book"])


async def _never_complete(_page) -> bool:
    return False


def _append_agent_log(session_dir: Optional[str], record: Dict):
    if not session_dir:
        return
    path = os.path.join(session_dir, "booking_agent_actions.jsonl")
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=True) + "\n")


async def _proof_click(page, x: int, y: int, logger: logging.Logger, label: str, session_dir: Optional[str] = None):
    await human_move(page, x, y)
    logger.info("Proof mode: mouse moved to %s target at (%s, %s).", label, x, y)
    if session_dir:
        before_path = os.path.join(session_dir, f"{label}_before_click.png")
        await page.screenshot(path=before_path, full_page=False)
        logger.info("Proof mode: saved before-click screenshot to %s", before_path)
    await asyncio.sleep(BOOKING_PROOF_PAUSE_SECONDS if BOOKING_PROOF_MODE else 0)
    await page.mouse.click(x, y, delay=120)
    if session_dir:
        after_path = os.path.join(session_dir, f"{label}_after_click.png")
        await asyncio.sleep(0.8)
        await page.screenshot(path=after_path, full_page=False)
        logger.info("Proof mode: saved after-click screenshot to %s", after_path)


async def prompt_booking_details() -> Optional[Dict]:
    answer = (await _prompt("Book a test now? [y/N]: ")).strip().lower()
    if answer not in {"y", "yes"}:
        return None

    requested_test = (await _prompt("Requested test name: ")).strip()
    if not requested_test:
        return None

    return {
        "requested_test": requested_test,
        "patient_name": (await _prompt("Patient full name: ")).strip(),
        "patient_mobile": (await _prompt("Patient mobile: ")).strip(),
        "patient_age": (await _prompt("Patient age: ")).strip(),
        "patient_gender": (await _prompt("Patient gender [Male/Female/Other]: ")).strip(),
        "patient_email": (await _prompt("Patient email (optional): ")).strip(),
        "patient_address": (await _prompt("Patient address (optional): ")).strip(),
        "patient_pincode": (await _prompt("Patient pincode (optional): ")).strip(),
    }


async def add_requested_test_to_cart(page, requested_test: str, logger: logging.Logger, session_dir: Optional[str] = None) -> bool:
    if await _requested_test_already_added(page, requested_test):
        logger.info("Requested test already appears to be in cart on the products page: %s", requested_test)
        return True

    exact_added = await _add_requested_test_via_search(page, requested_test, logger)
    if exact_added:
        logger.info("Added requested test through the page search flow: %s", requested_test)
        return True

    if BOOKING_AGENT_MODE:
        logger.info("Exact DOM add path failed; using Grok-guided fallback for: %s", requested_test)
        return await agent_add_requested_test_to_cart(page, requested_test, logger, session_dir=session_dir)

    search_box = page.locator('input[placeholder*="search" i], input[name*="search" i], input[id*="search" i]')
    if await search_box.count() > 0:
        try:
            await _human_click_locator(page, search_box.first)
            await search_box.first.fill("")
            await human_type(page, requested_test)
            await page.wait_for_load_state("networkidle", timeout=5000)
            logger.info("Used on-page search to narrow products for: %s", requested_test)
        except Exception:
            logger.info("On-page search was available but could not be used cleanly; falling back to card matching.")

    items = page.locator(PRODUCT_ITEM_SELECTOR)
    count = await items.count()
    best_index = -1
    best_score = 0

    for index in range(count):
        try:
            text = await items.nth(index).inner_text()
        except Exception:
            continue
        score = _score_match(requested_test, text)
        if score > best_score:
            best_score = score
            best_index = index

    if best_index < 0 or best_score == 0:
        logger.warning("No matching product found for requested test: %s", requested_test)
        return False

    card = items.nth(best_index)
    add_button = card.get_by_role("link", name=re.compile(r"add to cart|add", re.I))
    if await add_button.count() == 0:
        add_button = card.get_by_role("button", name=re.compile(r"add to cart|add", re.I))
    if await add_button.count() == 0:
        logger.warning("Matching product found, but Add To Cart control was not found.")
        return False

    clicked = await _human_click_locator(page, add_button.first)
    if not clicked:
        logger.warning("Add To Cart control was found but could not be clicked.")
        return False
    await page.wait_for_load_state("networkidle", timeout=10000)
    logger.info("Added requested test to cart: %s", requested_test)
    return True


async def _requested_test_already_added(page, requested_test: str) -> bool:
    wanted = _normalize(requested_test)
    known_button_id = KNOWN_BOOK_BUTTON_IDS.get(wanted)
    if known_button_id:
        delete_button = page.locator(f"#{known_button_id.replace('Bookbtn_', 'Deletebtn_')}").first
        try:
            if await delete_button.count() > 0 and await delete_button.is_visible():
                return True
        except Exception:
            pass

    try:
        return await page.evaluate(
            """(requested) => {
                const normalize = (value) => (value || '').toLowerCase().replace(/[^a-z0-9]+/g, ' ').trim();
                const wanted = normalize(requested);
                const deletes = Array.from(document.querySelectorAll('button[id^="Deletebtn_"], a[id^="Deletebtn_"]'));
                for (const button of deletes) {
                    if (!(button.offsetWidth || button.offsetHeight || button.getClientRects().length)) continue;
                    const card = button.closest('.col-md-3, .col-sm-6, .col-xs-12, .LMEaN, .products-box, .cart-box, div');
                    const text = normalize(card ? card.innerText || '' : '');
                    if (text.includes(wanted)) return true;
                }
                return false;
            }""",
            requested_test,
        )
    except Exception:
        return False


async def _add_requested_test_via_search(page, requested_test: str, logger: logging.Logger) -> bool:
    search_box = page.locator("#search")
    if await search_box.count() == 0:
        return False

    try:
        field = search_box.first
        await _human_click_locator(page, field)
        await field.fill("")
        await human_type(page, requested_test, typo_probability=0.0)
        await asyncio.sleep(1.5)
    except Exception:
        return False

    known_button_id = KNOWN_BOOK_BUTTON_IDS.get(_normalize(requested_test))
    if known_button_id:
        known_button = page.locator(f"#{known_button_id}").first
        try:
            if await known_button.count() > 0:
                clicked = await _human_click_locator(page, known_button)
                if clicked:
                    await _settle_after_click(page)
                    logger.info("Used stable Thyrocare button id %s for %s", known_button_id, requested_test)
                    return True
        except Exception:
            pass

    match = await page.evaluate(
        """(requested) => {
            const normalize = (value) => (value || '').toLowerCase().replace(/[^a-z0-9]+/g, ' ').trim();
            const wanted = normalize(requested);
            const buttons = Array.from(document.querySelectorAll('button[id^="Bookbtn_"]'));
            let best = null;
            let bestScore = 0;
            for (const button of buttons) {
                if (!(button.offsetWidth || button.offsetHeight || button.getClientRects().length)) continue;
                let parsedName = '';
                const hidden = button.querySelector('span.hide');
                if (hidden && hidden.textContent) {
                    try {
                        parsedName = JSON.parse(hidden.textContent).name || '';
                    } catch (e) {}
                }
                const exact = normalize(parsedName) === wanted;
                const wrapper = button.closest('.LMEaN');
                const wrapperText = normalize(wrapper ? wrapper.innerText || '' : '');
                const tokenScore = wanted.split(' ').filter(Boolean).reduce((acc, token) => acc + (wrapperText.includes(token) ? 1 : 0), 0);
                const score = exact ? 1000 + tokenScore : tokenScore;
                if (score > bestScore) {
                    bestScore = score;
                    best = {
                        buttonId: button.id,
                        deleteId: button.id.replace('Bookbtn_', 'Deletebtn_'),
                        addedId: button.id.replace('Bookbtn_', 'Addedbtn_'),
                        parsedName,
                        wrapperText: wrapper ? wrapper.innerText || '' : ''
                    };
                }
            }
            return bestScore >= 1000 ? best : null;
        }""",
        requested_test,
    )

    if not match:
        logger.warning("Search field was used but no exact DOM-matched Book button was found for %s", requested_test)
        return False

    book_button = page.locator(f"#{match['buttonId']}")
    if await book_button.count() == 0:
        logger.warning("Matched Book button id %s was not found.", match["buttonId"])
        return False

    clicked = await _human_click_locator(page, book_button.first)
    if not clicked:
        return False
    await _settle_after_click(page)
    return True


async def _ensure_booknow_page(page, logger: logging.Logger) -> bool:
    if await _wait_for_booknow_dom(page, timeout=2500):
        return True

    bag_link = page.locator('a.icons-btn.bag[href*="/Booking/BookNow"]').first
    if await bag_link.count() > 0:
        await _human_click_locator(page, bag_link)
        await _settle_after_click(page)
        if await _wait_for_booknow_dom(page):
            return True

    try:
        await page.goto(BOOKING_BOOKNOW_URL, wait_until="domcontentloaded")
        await _settle_after_click(page)
    except Exception:
        logger.warning("Could not open BookNow page cleanly.")
        return False
    return await _wait_for_booknow_dom(page)


async def open_booknow_and_validate_cart(page, requested_test: str, logger: logging.Logger, cart_page=None) -> bool:
    ok = await _ensure_booknow_page(page, logger)
    if not ok:
        logger.warning("BookNow page was not available for cart validation from dashboard tab.")
        return False
    target_page = page
    if cart_page:
        try:
            await cart_page.goto(BOOKING_BOOKNOW_URL, wait_until="domcontentloaded")
            await _settle_after_click(cart_page)
            if await _wait_for_booknow_dom(cart_page, timeout=5000):
                target_page = cart_page
        except Exception:
            target_page = page
    return await ensure_only_requested_test_in_cart(target_page, requested_test, logger)


async def ensure_only_requested_test_in_cart(page, requested_test: str, logger: logging.Logger) -> bool:
    requested_norm = _normalize(requested_test)
    cart_body = page.locator("#CartDiv > table > tbody").first
    if await cart_body.count() == 0:
        logger.warning("BookNow page loaded but #CartDiv > table > tbody was not found.")
        return False

    rows = cart_body.locator("tr")
    row_count = await rows.count()
    if row_count == 0:
        logger.warning("BookNow cart body was found, but it has no cart rows.")
        return False

    matching_rows = 0
    removable_non_target_rows = []

    for index in range(row_count):
        row = rows.nth(index)
        try:
            row_text = await row.inner_text()
        except Exception:
            row_text = ""
        row_norm = _normalize(row_text)
        if requested_norm and requested_norm in row_norm:
            matching_rows += 1
            continue

        delete_control = row.locator('a:has(i.fa-trash), button:has(i.fa-trash), i.fa-trash').first
        if await delete_control.count() > 0:
            removable_non_target_rows.append(delete_control)

    if matching_rows == 0:
        logger.warning("Requested test was not found in the BookNow cart panel.")
        return False

    if not removable_non_target_rows:
        return True

    logger.warning(
        "Multiple cart items detected. Removing %s non-target item(s) from the cart page.",
        len(removable_non_target_rows),
    )
    for delete_control in removable_non_target_rows:
        await _human_click_locator(page, delete_control)
        await _settle_after_click(page)

    await asyncio.sleep(1.0)
    return await ensure_only_requested_test_in_cart(page, requested_test, logger)


async def agent_add_requested_test_to_cart(
    page,
    requested_test: str,
    logger: logging.Logger,
    session_dir: Optional[str] = None,
) -> bool:
    return await _run_booking_agent_goal(
        page,
        goal=(
            f"Add only the Thyrocare test '{requested_test}' to cart from the visible products page. "
            "If the target test is already visible on screen, do not scroll. "
            "Click the Add To Cart nearest that test name."
        ),
        logger=logger,
        session_dir=session_dir,
        success_check=_booking_progress_detected,
    )


async def agent_cleanup_cart_for_target(
    page,
    requested_test: str,
    logger: logging.Logger,
    session_dir: Optional[str] = None,
) -> bool:
    return await _run_booking_agent_goal(
        page,
        goal=(
            f"Open the cart if needed and make sure only the requested test '{requested_test}' remains selected. "
            "If any other test is selected and a visible Remove/Delete control exists for it, click that. "
            "If the cart already contains only the requested test, stop."
        ),
        logger=logger,
        session_dir=session_dir,
        success_check=_never_complete,
    )


async def agent_continue_booking_flow(
    page,
    requested_test: str,
    logger: logging.Logger,
    session_dir: Optional[str] = None,
) -> bool:
    return await _run_booking_agent_goal(
        page,
        goal=(
            f"Continue the booking flow for the requested test '{requested_test}' until the patient details page is visible. "
            "Prefer Cart, Basket, Continue, Proceed, Next, Checkout, Book, or similar visible controls. "
            "Do not scroll if the needed button is already visible."
        ),
        logger=logger,
        session_dir=session_dir,
        success_check=_patient_details_visible,
    )


async def _run_booking_agent_goal(
    page,
    goal: str,
    logger: logging.Logger,
    session_dir: Optional[str] = None,
    success_check=None,
) -> bool:
    history = []
    if success_check is None:
        success_check = _booking_progress_detected

    for step in range(1, BOOKING_AGENT_MAX_STEPS + 1):
        screenshot_path = await capture_viewport_screenshot(page, prefix=f"booking_agent_step_{step}", session_dir=session_dir)
        action = await plan_booking_action(screenshot_path, goal=goal, logger=logger, history=history)
        if not isinstance(action, dict) or "action" not in action:
            action = {"action": "noop"}

        logger.info("Booking agent step %s decided: %s", step, action)
        _append_agent_log(
            session_dir,
            {
                "step": step,
                "screenshot": screenshot_path,
                "action": action,
            },
        )
        history.append(action)

        if action.get("action") == "stop":
            logger.info("Booking agent stopped: %s", action.get("reason", "no reason"))
            return await success_check(page)

        await execute_action(page, action, logger)
        await asyncio.sleep(1.0)

        if await success_check(page):
            logger.info("Booking agent detected cart/patient progression after step %s.", step)
            return True

    logger.warning("Booking agent exhausted %s steps without confirming progress.", BOOKING_AGENT_MAX_STEPS)
    return False


async def add_visible_box_to_cart(page, box_index: int, logger: logging.Logger, session_dir: Optional[str] = None) -> bool:
    if box_index < 1:
        logger.warning("Visible box index must be 1 or greater.")
        return False

    visible_actions = await page.evaluate(
        """
        () => {
          const viewportHeight = window.innerHeight || document.documentElement.clientHeight;
          const viewportWidth = window.innerWidth || document.documentElement.clientWidth;
          const nodes = Array.from(document.querySelectorAll('a, button, input[type="button"], input[type="submit"]'));
          const seen = new Set();
          const actions = [];
          for (const node of nodes) {
            const raw = (node.innerText || node.value || node.textContent || '').replace(/\\s+/g, ' ').trim();
            if (!raw) continue;
            const text = raw.toLowerCase();
            if (!(text.includes('add to cart') || text === 'add' || text === 'remove')) continue;
            const rect = node.getBoundingClientRect();
            if (!rect.width || !rect.height) continue;
            if (rect.bottom <= 0 || rect.right <= 0 || rect.top >= viewportHeight || rect.left >= viewportWidth) continue;
            const style = window.getComputedStyle(node);
            if (style.visibility === 'hidden' || style.display === 'none' || Number(style.opacity || '1') === 0) continue;
            const key = [Math.round(rect.left), Math.round(rect.top), Math.round(rect.width), Math.round(rect.height), text].join(':');
            if (seen.has(key)) continue;
            seen.add(key);
            actions.push({
              text: raw,
              left: rect.left,
              top: rect.top,
              width: rect.width,
              height: rect.height
            });
          }
          actions.sort((a, b) => (Math.round(a.top / 20) - Math.round(b.top / 20)) || (a.left - b.left));
          return actions;
        }
        """
    )

    logger.info("Visible cart scan found %s unique on-screen controls.", len(visible_actions))
    if len(visible_actions) >= box_index:
        chosen = visible_actions[box_index - 1]
        x = int(chosen["left"] + chosen["width"] / 2)
        y = int(chosen["top"] + chosen["height"] / 2)
        await _proof_click(page, x, y, logger, f"visible_box_{box_index}", session_dir=session_dir)
        await _settle_after_click(page)
        logger.info("Clicked Add To Cart for visible box %s using live page controls.", box_index)
        return True

    if not ocr_available():
        logger.warning("Could not find enough visible Add To Cart controls and OCR is unavailable.")
        return False

    screenshot_path = await capture_viewport_screenshot(page, prefix="visible_boxes")
    lines = group_boxes_into_lines(extract_text_boxes(screenshot_path))
    action_lines = []
    for line in lines:
        lower = line["text"].lower()
        occurrences = lower.count("add to cart") + lower.count("remove")
        for _ in range(occurrences):
            action_lines.append(line)

    action_lines = sorted(action_lines, key=lambda line: (round(line["top"] / 20), line["left"]))
    if len(action_lines) < box_index:
        logger.warning("Only found %s visible cart actions on screen; cannot click box %s.", len(action_lines), box_index)
        return False

    target = action_lines[box_index - 1]
    x = int((target["left"] + target["right"]) / 2)
    y = int((target["top"] + target["bottom"]) / 2)
    await _proof_click(page, x, y, logger, f"visible_box_{box_index}_ocr", session_dir=session_dir)
    await _settle_after_click(page)
    logger.info("Clicked Add To Cart for visible box %s using OCR coordinates.", box_index)
    return True


async def _vision_click_add_to_cart(page, requested_test: str, logger: logging.Logger) -> bool:
    if not ocr_available():
        return False

    viewport = page.viewport_size or {"height": 900}
    viewport_height = max(int(viewport.get("height", 900)), 400)
    total_height = await page.evaluate("() => Math.max(document.body.scrollHeight, document.documentElement.scrollHeight)")
    step = max(viewport_height - 180, 250)
    offset = 0
    seen_offsets = set()

    while offset < total_height:
        if offset in seen_offsets:
            break
        seen_offsets.add(offset)

        await page.evaluate("(y) => window.scrollTo(0, y)", offset)
        await asyncio.sleep(0.8)

        screenshot_path = await capture_viewport_screenshot(page, prefix="booking_target")
        boxes = extract_text_boxes(screenshot_path)
        lines = group_boxes_into_lines(boxes)
        if lines:
            best_line = None
            best_score = 0
            for line in lines:
                score = _line_score(requested_test, line["text"])
                if score > best_score:
                    best_score = score
                    best_line = line

            if best_line and best_score > 0:
                candidate_buttons = []
                for line in lines:
                    lower = line["text"].lower()
                    if "add to cart" in lower or lower == "add":
                        candidate_buttons.append(line)

                if candidate_buttons:
                    target_button = min(
                        candidate_buttons,
                        key=lambda line: (
                            abs(line["top"] - best_line["bottom"]),
                            abs(line["left"] - best_line["left"]),
                        ),
                    )

                    x = int((target_button["left"] + target_button["right"]) / 2)
                    y = int((target_button["top"] + target_button["bottom"]) / 2)
                    await human_click(page, x, y)
                    await _settle_after_click(page)
                    logger.info("Added requested test via OCR vision click: %s", requested_test)
                    return True

        current_scroll = await page.evaluate("() => window.scrollY")
        if current_scroll + viewport_height >= total_height:
            break
        offset += step

    await page.evaluate("() => window.scrollTo(0, 0)")
    return False


async def _fill_text_field(page, patterns, value: str) -> bool:
    if not value:
        return False

    selector = ", ".join(
        f'input[name*="{pattern}" i], input[id*="{pattern}" i], textarea[name*="{pattern}" i], textarea[id*="{pattern}" i]'
        for pattern in patterns
    )
    locator = page.locator(selector)
    if await locator.count() == 0:
        return False

    await _human_click_locator(page, locator.first)
    await locator.first.fill("")
    await human_type(page, value)
    return True


async def _fill_first_matching(page, selectors, value: str) -> bool:
    if not value:
        return False
    for selector in selectors:
        locator = page.locator(f"#customer_info > div > form {selector}")
        try:
            if await locator.count() == 0:
                continue
            target = locator.first
            if not await target.is_visible():
                continue
            await _human_click_locator(page, target)
            await target.fill("")
            await human_type(page, value, typo_probability=0.0)
            return True
        except Exception:
            continue
    return False


async def _fill_by_id_or_name(page, keys, value: str) -> bool:
    if not value:
        return False
    selectors = []
    for key in keys:
        selectors.extend(
            [
                f'input#{key}',
                f'input[name="{key}"]',
                f'select#{key}',
                f'select[name="{key}"]',
                f'textarea#{key}',
                f'textarea[name="{key}"]',
            ]
        )
    return await _fill_first_matching(page, selectors, value)


async def _click_form_button(page, keys) -> bool:
    for key in keys:
        selectors = [
            f'#customer_info > div > form button#{key}',
            f'#customer_info > div > form input#{key}',
            f'#customer_info > div > form button[name="{key}"]',
            f'#customer_info > div > form input[name="{key}"]',
        ]
        for selector in selectors:
            locator = page.locator(selector)
            try:
                if await locator.count() == 0:
                    continue
                if not await locator.first.is_visible():
                    continue
                await _human_click_locator(page, locator.first)
                await _settle_after_click(page)
                return True
            except Exception:
                continue
    return False


async def _click_first_visible(page, selectors) -> bool:
    for selector in selectors:
        locator = page.locator(selector)
        try:
            if await locator.count() == 0:
                continue
            target = locator.first
            if not await target.is_visible():
                continue
            await _human_click_locator(page, target)
            await _settle_after_click(page)
            return True
        except Exception:
            continue
    return False


async def _collect_select_options(page, selectors):
    for selector in selectors:
        locator = page.locator(selector).first
        try:
            if await locator.count() == 0 or not await locator.is_visible():
                continue
            options = await locator.locator("option").evaluate_all(
                """options => options.map((o) => ({
                    value: (o.value || '').trim(),
                    text: (o.textContent || '').trim(),
                    disabled: !!o.disabled
                }))"""
            )
            filtered = []
            for option in options:
                text = (option.get("text") or "").lower()
                value = (option.get("value") or "").strip()
                if option.get("disabled") or not value:
                    continue
                if any(token in text for token in ["select", "choose", "--"]):
                    continue
                filtered.append(option)
            return locator, filtered
        except Exception:
            continue
    return None, []


async def _appointment_step_present(page) -> bool:
    try:
        body_text = await page.locator("body").inner_text()
    except Exception:
        body_text = ""
    lowered = body_text.lower()
    return any(token in lowered for token in ["appointment", "slot", "time slot", "booking date", "fix appointment", "schedule"])


async def _dismiss_ok_popup(page, logger: logging.Logger) -> bool:
    exact = page.locator("#alertMessageContent > div.action-bar > input").first
    try:
        if await exact.count() > 0 and await exact.is_visible():
            try:
                await exact.click(force=True)
            except Exception:
                await page.evaluate(
                    """() => {
                        const el = document.querySelector('#alertMessageContent > div.action-bar > input');
                        if (el) el.click();
                    }"""
                )
            await asyncio.sleep(0.5)
            logger.info("Dismissed appointment error popup with exact Thyrocare OK button.")
            return True
    except Exception:
        pass

    selectors = [
        "#alertMessageContent > div.action-bar > input",
        "#alertMessageContent input",
        'button:has-text("OK")',
        'button:has-text("Ok")',
        'a:has-text("OK")',
        'input[value="OK"]',
        '.swal2-confirm',
        '.bootbox-accept',
        '.modal button:has-text("OK")',
        '.modal button:has-text("Ok")',
    ]
    clicked = await _click_first_visible(page, selectors)
    if clicked:
        logger.info("Dismissed appointment error popup with OK.")
        return True
    return False


async def _appointment_error_present(page) -> bool:
    try:
        body_text = await page.locator("body").inner_text()
    except Exception:
        body_text = ""
    lowered = body_text.lower()
    return any(
        token in lowered
        for token in [
            "not available",
            "slot unavailable",
            "time slot unavailable",
            "please select another",
            "already booked",
            "try another slot",
        ]
    )


async def _set_gender(page, value: str) -> bool:
    if not value:
        return False

    try:
        locator = page.get_by_label(re.compile(value, re.I))
        if await locator.count() > 0:
            await locator.first.check()
            return True
    except Exception:
        pass

    try:
        select = page.locator('select[name*="gender" i], select[id*="gender" i]')
        if await select.count() > 0:
            await select.first.select_option(label=value)
            return True
    except Exception:
        pass

    return False


async def fill_booking_form(page, details: Dict, logger: logging.Logger):
    form = page.locator("#customer_info > div > form").first
    if await form.count() == 0:
        logger.warning("Customer form #customer_info > div > form was not found.")
        return

    full_name = (details.get("patient_name", "") or "").strip()
    first_name, _, last_name = full_name.partition(" ")

    await _fill_by_id_or_name(page, ["Mobile"], details.get("patient_mobile", ""))
    await _click_form_button(page, ["checkcustomer"])
    await _fill_by_id_or_name(page, ["Pincode"], details.get("patient_pincode", ""))
    await _click_form_button(page, ["CheckPin"])
    if first_name:
        await _fill_by_id_or_name(page, ["firstname_0"], first_name)
    if last_name:
        await _fill_by_id_or_name(page, ["lastname_0"], last_name)
    await _fill_by_id_or_name(page, ["Email"], details.get("patient_email", ""))
    await _set_gender(page, details.get("patient_gender", ""))
    await _fill_by_id_or_name(page, ["Age_0"], details.get("patient_age", ""))
    await _fill_by_id_or_name(page, ["flat"], details.get("patient_house", ""))
    await _fill_by_id_or_name(page, ["Address"], details.get("patient_address", ""))
    await _fill_by_id_or_name(page, ["Landmark"], details.get("patient_landmark", ""))
    logger.info("Attempted to fill booking form from terminal-provided details.")


async def submit_booking(page, logger: logging.Logger) -> bool:
    selectors = [
        '#customer_info > div > form button:has-text("Confirm Booking")',
        '#customer_info > div > form a:has-text("Confirm Booking")',
        '#customer_info > div > form input[value*="Confirm Booking" i]',
        'button:has-text("Confirm Booking")',
        'a:has-text("Confirm Booking")',
        'input[value*="Confirm Booking" i]',
        '#customer_info > div > form button:has-text("Book Now")',
        '#customer_info > div > form a:has-text("Book Now")',
        '#customer_info > div > form input[value*="Book Now" i]',
        'button:has-text("Book Now")',
        'a:has-text("Book Now")',
        'input[value*="Book Now" i]',
    ]
    clicked = await _click_first_visible(page, selectors)
    if clicked:
        logger.info("Clicked final booking button on BookNow page.")
        return True

    try:
        confirm_locator = page.get_by_role("button", name=re.compile(r"confirm booking|book now", re.I))
        if await confirm_locator.count() > 0 and await confirm_locator.first.is_visible():
            await _human_click_locator(page, confirm_locator.first)
            await _settle_after_click(page)
            logger.info("Clicked final booking button on BookNow page.")
            return True
    except Exception:
        pass

    logger.warning("Final Confirm Booking / Book Now button was not found or clickable.")
    return False


async def _select_first_option(page, selectors) -> bool:
    locator, options = await _collect_select_options(page, selectors)
    if not locator:
        return False
    for option in options:
        try:
            await locator.select_option(value=option["value"])
            return True
        except Exception:
            continue
    return False


async def _click_first_slot_like_control(page, mode: str) -> bool:
    return await _click_slot_like_control_by_index(page, mode, 0)


async def _wait_for_apptslot_controls(page, timeout_ms: int = 3000):
    deadline = asyncio.get_running_loop().time() + (timeout_ms / 1000)
    while asyncio.get_running_loop().time() < deadline:
        locator = page.locator('[id^="Apptslot"]')
        try:
            count = await locator.count()
            if count > 0:
                return locator, count
        except Exception:
            pass
        await asyncio.sleep(0.25)
    return page.locator('[id^="Apptslot"]'), 0


async def _click_slot_like_control_by_index(page, mode: str, target_index: int) -> bool:
    if mode == "time":
        slot_locator, slot_count = await _wait_for_apptslot_controls(page)
        if target_index < slot_count:
            direct_slot = slot_locator.nth(target_index)
        else:
            direct_slot = page.locator(f'[id^="Apptslot"]').nth(target_index)
        try:
            if await direct_slot.count() > 0 and await direct_slot.is_visible():
                control_type = (await direct_slot.get_attribute("type") or "").lower()
                if control_type == "radio":
                    await direct_slot.check()
                else:
                    await _human_click_locator(page, direct_slot)
                await _settle_after_click(page)
                return True
        except Exception:
            pass

    time_pattern = re.compile(r"\b\d{1,2}[:.]\d{2}\b|\b\d{1,2}\s?(?:am|pm)\b", re.I)
    locator = page.locator("button, a, label, td, span, div, input[type='radio']")
    count = await locator.count()
    matched_index = 0
    seen = set()
    for index in range(min(count, 400)):
        item = locator.nth(index)
        try:
            if not await item.is_visible():
                continue
            text = ""
            try:
                text = (await item.inner_text()) or ""
            except Exception:
                pass
            text = re.sub(r"\s+", " ", text).strip()
            lowered = text.lower()
            if mode == "date":
                if not re.search(r"\b\d{1,2}\b", text):
                    continue
                if time_pattern.search(text):
                    continue
                if any(token in lowered for token in ["am", "pm", "slot", "time"]):
                    continue
                if any(token in lowered for token in ["previous", "next", "month", "week", "sun", "mon", "tue", "wed", "thu", "fri", "sat"]):
                    continue
            else:
                if not time_pattern.search(text):
                    continue
            if any(token in lowered for token in ["not available", "unavailable", "full", "closed", "disable"]):
                continue
            key = (mode, lowered)
            if key in seen:
                continue
            seen.add(key)
            if matched_index != target_index:
                matched_index += 1
                continue
            role = await item.get_attribute("type")
            if role == "radio":
                await item.check()
            else:
                await _human_click_locator(page, item)
            await _settle_after_click(page)
            return True
        except Exception:
            continue
    return False


async def complete_appointment_step(page, logger: logging.Logger) -> bool:
    await asyncio.sleep(1.0)
    await _dismiss_ok_popup(page, logger)
    if not await _appointment_step_present(page):
        logger.info("No separate appointment date/time step detected after booking submit.")
        return False

    date_selectors = [
        'select[name*="date" i]',
        'select[id*="date" i]',
        'select[name*="appointment" i]',
        'select[id*="appointment" i]',
    ]
    time_selectors = [
        'select[name*="time" i]',
        'select[id*="time" i]',
        'select[name*="slot" i]',
        'select[id*="slot" i]',
    ]

    date_locator, date_options = await _collect_select_options(page, date_selectors)
    time_locator, time_options = await _collect_select_options(page, time_selectors)

    if date_locator and time_locator and date_options and time_options:
        for date_option in date_options:
            try:
                await date_locator.select_option(value=date_option["value"])
                logger.info("Selected appointment date candidate: %s", date_option["text"] or date_option["value"])
                await asyncio.sleep(0.5)
            except Exception:
                continue

            current_time_locator, current_time_options = await _collect_select_options(page, time_selectors)
            if not current_time_locator:
                current_time_locator, current_time_options = time_locator, time_options

            for time_option in current_time_options:
                try:
                    await current_time_locator.select_option(value=time_option["value"])
                    logger.info("Selected appointment time candidate: %s", time_option["text"] or time_option["value"])
                    await asyncio.sleep(0.5)
                except Exception:
                    continue

                dialog_state = {"seen": False, "message": ""}

                async def handle_dialog(dialog):
                    dialog_state["seen"] = True
                    dialog_state["message"] = dialog.message
                    await dialog.accept()

                page.once("dialog", handle_dialog)
                submitted = await _click_first_visible(
                    page,
                    [
                        'button:has-text("Confirm")',
                        'button:has-text("Book")',
                        'button:has-text("Schedule")',
                        'button:has-text("Submit")',
                        'a:has-text("Confirm")',
                        'a:has-text("Book")',
                        'input[value*="Confirm" i]',
                        'input[value*="Book" i]',
                        'input[value*="Schedule" i]',
                        'input[value*="Submit" i]',
                    ],
                )
                if not submitted:
                    logger.warning("Appointment step was detected, but the final appointment confirmation control was not found.")
                    return False

                await asyncio.sleep(1.2)
                popup_dismissed = await _dismiss_ok_popup(page, logger)
                if dialog_state["seen"] or popup_dismissed or await _appointment_error_present(page):
                    logger.warning(
                        "Appointment slot was unavailable%s. Trying the next slot.",
                        f": {dialog_state['message']}" if dialog_state["message"] else "",
                    )
                    await _dismiss_ok_popup(page, logger)
                    continue

                if not await _appointment_step_present(page):
                    logger.info("Submitted appointment date/time selection.")
                    return True

        logger.warning("No available appointment date/time combination could be confirmed.")
        return False

    submit_selectors = [
        'button:has-text("Confirm")',
        'button:has-text("Book")',
        'button:has-text("Schedule")',
        'button:has-text("Submit")',
        'a:has-text("Confirm")',
        'a:has-text("Book")',
        'input[value*="Confirm" i]',
        'input[value*="Book" i]',
        'input[value*="Schedule" i]',
        'input[value*="Submit" i]',
    ]

    for date_index in range(0, 12):
        date_selected = await _select_first_option(page, [*date_selectors]) if date_index == 0 else False
        if not date_selected:
            date_selected = await _click_slot_like_control_by_index(page, "date", date_index)
        if not date_selected:
            if date_index == 0:
                logger.warning("No appointment date control could be selected.")
            break
        logger.info("Selected appointment date candidate #%s.", date_index + 1)
        await asyncio.sleep(2.0)

        for time_index in range(0, 24):
            time_selected = await _select_first_option(page, [*time_selectors]) if time_index == 0 else False
            if not time_selected:
                time_selected = await _click_slot_like_control_by_index(page, "time", time_index)
            if not time_selected:
                if time_index == 0:
                    logger.info("No time slot was available for appointment date candidate #%s.", date_index + 1)
                break
            logger.info("Selected appointment time candidate #%s.", time_index + 1)
            await asyncio.sleep(0.5)

            dialog_state = {"seen": False, "message": ""}

            async def handle_dialog(dialog):
                dialog_state["seen"] = True
                dialog_state["message"] = dialog.message
                await dialog.accept()

            page.once("dialog", handle_dialog)
            submitted = await _click_first_visible(page, submit_selectors)
            if not submitted:
                logger.warning("Appointment step was detected, but the final appointment confirmation control was not found.")
                return False

            await asyncio.sleep(1.2)
            popup_dismissed = await _dismiss_ok_popup(page, logger)
            if dialog_state["seen"] or popup_dismissed or await _appointment_error_present(page):
                logger.warning(
                    "Appointment slot was unavailable%s. Trying the next slot.",
                    f": {dialog_state['message']}" if dialog_state["message"] else "",
                )
                await _dismiss_ok_popup(page, logger)
                continue

            if not await _appointment_step_present(page):
                logger.info("Submitted appointment date/time selection.")
                return True

    logger.warning("Chosen appointment slots were unavailable across the retry loop.")
    return False


async def open_mybookings_and_log_booking_id(page, logger: logging.Logger) -> Optional[str]:
    my_bookings_link = page.locator('a[href*="MyBookings" i], a:has-text("My Bookings")').first
    try:
        if await my_bookings_link.count() > 0:
            await _human_click_locator(page, my_bookings_link)
            await _settle_after_click(page)
        else:
            await page.goto(BOOKING_MYBOOKINGS_URL, wait_until="domcontentloaded")
            await _settle_after_click(page)
    except Exception:
        try:
            await page.goto(BOOKING_MYBOOKINGS_URL, wait_until="domcontentloaded")
            await _settle_after_click(page)
        except Exception:
            logger.warning("Could not open My Bookings page after booking submission.")
            return None

    try:
        page_text = await page.locator("body").inner_text()
    except Exception:
        page_text = ""

    patterns = [
        r"Booking\s*ID\s*[:#-]?\s*([A-Z0-9-]+)",
        r"Book(?:ing)?\s*No\.?\s*[:#-]?\s*([A-Z0-9-]+)",
        r"Order\s*ID\s*[:#-]?\s*([A-Z0-9-]+)",
        r"Ref(?:erence)?\s*ID\s*[:#-]?\s*([A-Z0-9-]+)",
    ]
    for pattern in patterns:
        match = re.search(pattern, page_text, re.I)
        if match:
            booking_id = match.group(1).strip()
            logger.info("Captured booking ID from My Bookings: %s", booking_id)
            return booking_id

    try:
        table_texts = await page.locator("table tr").all_inner_texts()
    except Exception:
        table_texts = []
    blocked_tokens = {
        "product",
        "products",
        "amount",
        "date",
        "time",
        "status",
        "order",
        "booking",
        "customer",
        "name",
    }
    for text in table_texts:
        matches = re.findall(r"\b[A-Z0-9-]{6,}\b", text)
        for candidate in matches:
            lowered = candidate.strip().lower()
            if lowered in blocked_tokens:
                continue
            if lowered.isalpha():
                continue
            if not any(ch.isdigit() for ch in lowered):
                continue
            booking_id = candidate.strip()
            logger.info("Captured booking ID from My Bookings table: %s", booking_id)
            return booking_id

    logger.warning("My Bookings page opened, but no booking ID could be extracted.")
    return None


async def open_booknow_and_prepare_booking(page, requested_test: str, details: Dict, logger: logging.Logger, cart_page=None) -> bool:
    ok = await _ensure_booknow_page(page, logger)
    if not ok:
        logger.warning("BookNow page was not available for booking preparation.")
        return False
    target_page = page
    if cart_page:
        try:
            await cart_page.goto(BOOKING_BOOKNOW_URL, wait_until="domcontentloaded")
            await _settle_after_click(cart_page)
            if await _wait_for_booknow_dom(cart_page, timeout=5000):
                target_page = cart_page
        except Exception:
            target_page = page
    cart_ok = await ensure_only_requested_test_in_cart(target_page, requested_test, logger)
    if not cart_ok:
        return False
    await fill_booking_form(target_page, details, logger)
    await asyncio.sleep(1.0)
    submitted = await submit_booking(target_page, logger)
    if submitted:
        await asyncio.sleep(1.5)
        await complete_appointment_step(target_page, logger)
        await asyncio.sleep(1.5)
        await open_mybookings_and_log_booking_id(target_page, logger)
    return True
