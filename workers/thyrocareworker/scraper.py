import asyncio
import logging
import random
import re
from typing import Dict, List, Optional

from .config import (
    PRODUCT_ITEM_SELECTOR,
    PRODUCT_LIST_URL,
    PRODUCT_NEXT_SELECTOR,
    PRODUCT_WAIT_SELECTOR,
    SCRAPE_BATCH_SIZE,
    SCRAPE_ITEM_DELAY_MAX,
    SCRAPE_ITEM_DELAY_MIN,
    SCRAPE_PAGE_DELAY_MAX,
    SCRAPE_PAGE_DELAY_MIN,
    SCRAPE_MAX_PAGES,
)


PRICE_RE = re.compile(r"(?:rs\.?|inr|mrp|₹)?\s*([0-9][0-9,]*\.?[0-9]*)", re.I)
NAME_RE = re.compile(r"^[A-Z0-9][A-Z0-9 ()+&,'./:-]{4,}$")


def _normalize_price(raw_value: Optional[str]) -> Optional[float]:
    if not raw_value:
        return None
    digits = raw_value.replace(",", "").strip()
    try:
        return float(digits)
    except Exception:
        return None


async def _wait_for_products(page):
    if PRODUCT_WAIT_SELECTOR:
        try:
            await page.locator(PRODUCT_WAIT_SELECTOR).first.wait_for(state="visible", timeout=15000)
            return
        except Exception:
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
                    return
                except Exception:
                    continue
    else:
        await page.wait_for_load_state("networkidle", timeout=15000)


async def wait_for_products(page):
    await _wait_for_products(page)


async def _paced_pause(min_seconds: float, max_seconds: float):
    await asyncio.sleep(random.uniform(min_seconds, max_seconds))


def _looks_like_product_card(raw_text: str) -> bool:
    text = " ".join((raw_text or "").split())
    if not text:
        return False
    lower = text.lower()
    has_cta = "add to cart" in lower or "remove" in lower
    has_test_meta = "tests" in lower or "test " in lower or "booked" in lower or "incentive" in lower
    has_price = "₹" in text or bool(PRICE_RE.search(text))
    if not has_cta:
        return False
    return has_test_meta or has_price


async def _candidate_items(page):
    selectors = [
        PRODUCT_ITEM_SELECTOR,
        ".products-box",
        ".cart-box",
        ".col-md-3",
    ]
    seen = set()
    items = []
    for selector in selectors:
        if not selector:
            continue
        locator = page.locator(selector)
        count = min(await locator.count(), 1000)
        for index in range(count):
            item = locator.nth(index)
            try:
                raw_text = " ".join((await item.inner_text()).split())
            except Exception:
                continue
            if not _looks_like_product_card(raw_text):
                continue
            key = raw_text[:200]
            if key in seen:
                continue
            seen.add(key)
            items.append(item)
    return items


async def _extract_products(page) -> List[Dict]:
    items = await _candidate_items(page)
    count = len(items)
    products: List[Dict] = []

    for index in range(count):
        item = items[index]
        try:
            if index > 0:
                await _paced_pause(SCRAPE_ITEM_DELAY_MIN, SCRAPE_ITEM_DELAY_MAX)
            raw_text = " ".join((await item.inner_text()).split())
            if not raw_text:
                continue
            if not _looks_like_product_card(raw_text):
                continue

            links = item.locator("a")
            product_url = None
            if await links.count() > 0:
                link_count = await links.count()
                for link_index in range(link_count):
                    href = await links.nth(link_index).get_attribute("href")
                    label = (await links.nth(link_index).inner_text()).strip().lower()
                    if href and not href.startswith("mailto:") and "add to cart" not in label:
                        product_url = href
                        break

            name = None
            for candidate in [".fw-bold", "h1", "h2", "h3", "h4", "strong", "b", "a", "td:first-child", "div"]:
                node = item.locator(candidate)
                node_count = min(await node.count(), 20)
                for node_index in range(node_count):
                    text = " ".join((await node.nth(node_index).inner_text()).split())
                    lower = text.lower()
                    if (
                        text
                        and len(text) > 4
                        and "add to cart" not in lower
                        and "remove" not in lower
                        and "incentive" not in lower
                        and "booked" not in lower
                        and "tests" not in lower
                        and "@" not in text
                        and NAME_RE.match(text)
                    ):
                        name = text
                        break
                if name:
                    break
            if not name:
                first_line = raw_text.split("Tests")[0].split("booked")[0].strip()
                name = first_line[:180]

            price = None
            for candidate in [".price", ".amount", ".rate", ".offer-price", ".selling-price"]:
                node = item.locator(candidate)
                if await node.count() > 0:
                    text = " ".join((await node.first.inner_text()).split())
                    match = PRICE_RE.search(text)
                    if match:
                        price = _normalize_price(match.group(1))
                        break
            if price is None:
                price_matches = PRICE_RE.findall(raw_text)
                if price_matches:
                    price = _normalize_price(price_matches[-1])

            fields = {}
            rows = item.locator("td, th, .label, .value, span, p, li, div")
            row_count = min(await rows.count(), 150)
            for row_index in range(row_count):
                text = " ".join((await rows.nth(row_index).inner_text()).split())
                if not text:
                    continue
                key_match = re.match(r"([A-Za-z][A-Za-z /_-]{1,40})\s*:\s*(.+)", text)
                if key_match:
                    key = re.sub(r"\s+", "_", key_match.group(1).strip().lower())
                    fields[key] = key_match.group(2).strip()

            booked_match = re.search(r"([0-9,]+)\s+booked", raw_text, re.I)
            tests_match = re.search(r"([0-9,]+)\s+Tests?", raw_text, re.I)
            incentive_match = re.search(r"Incentive\s*₹?\s*([0-9,]+(?:\.[0-9]+)?)", raw_text, re.I)

            products.append(
                {
                    "name": name,
                    "price": price,
                    "currency": "INR" if price is not None else None,
                    "product_url": product_url,
                    "tests_count": int(tests_match.group(1).replace(",", "")) if tests_match else None,
                    "booked_count": int(booked_match.group(1).replace(",", "")) if booked_match else None,
                    "incentive": _normalize_price(incentive_match.group(1)) if incentive_match else None,
                    "raw_text": raw_text,
                    "fields": fields,
                    "source_url": page.url,
                }
            )
        except Exception:
            continue

    deduped: List[Dict] = []
    seen = set()
    for product in products:
        key = product.get("product_url") or product.get("name") or product.get("raw_text")
        if key in seen:
            continue
        seen.add(key)
        deduped.append(product)
    return deduped


async def extract_visible_products_from_dom(page, logger: logging.Logger) -> List[Dict]:
    products = await _extract_products(page)
    if products:
        logger.info("Extracted %s products directly from the live DOM.", len(products))
    normalized = []
    for product in products:
        item = dict(product)
        live_price = item.pop("price", None)
        item["mrp_price"] = live_price
        item["selling_price"] = round(live_price * 1.10, 2) if live_price is not None else None
        item["currency"] = "INR" if live_price is not None else None
        normalized.append(item)
    return normalized


async def extract_products_by_scrolling_dom(page, logger: logging.Logger) -> List[Dict]:
    await _wait_for_products(page)
    viewport = page.viewport_size or {"height": 900}
    viewport_height = max(int(viewport.get("height", 900)), 400)
    total_height = await page.evaluate("() => Math.max(document.body.scrollHeight, document.documentElement.scrollHeight)")
    step = max(viewport_height - 220, 250)
    seen_keys = set()
    merged = []
    offset = 0

    while offset < total_height:
        await page.evaluate("(y) => window.scrollTo(0, y)", offset)
        await _paced_pause(SCRAPE_PAGE_DELAY_MIN, SCRAPE_PAGE_DELAY_MAX)
        visible = await extract_visible_products_from_dom(page, logger)
        for product in visible:
            key = (product.get("name"), product.get("mrp_price"))
            if key in seen_keys:
                continue
            seen_keys.add(key)
            merged.append(product)
        current_scroll = await page.evaluate("() => window.scrollY")
        if current_scroll + viewport_height >= total_height:
            break
        offset += step

    await page.evaluate("() => window.scrollTo(0, 0)")
    if merged:
        logger.info("Collected %s unique products by scrolling the live DOM.", len(merged))
    else:
        logger.info("Live DOM scrolling did not detect any product cards on this run.")
    return merged


async def _go_to_next_page(page) -> bool:
    if PRODUCT_NEXT_SELECTOR:
        next_button = page.locator(PRODUCT_NEXT_SELECTOR).first
        if await next_button.count() == 0:
            return False
        disabled = await next_button.get_attribute("disabled")
        aria_disabled = await next_button.get_attribute("aria-disabled")
        classes = await next_button.get_attribute("class") or ""
        if disabled is not None or aria_disabled == "true" or "disabled" in classes.lower():
            return False
        await next_button.click()
        await _paced_pause(SCRAPE_PAGE_DELAY_MIN, SCRAPE_PAGE_DELAY_MAX)
        return True
    return False


async def scrape_products(page, logger: logging.Logger, existing_keys=None) -> List[Dict]:
    if PRODUCT_LIST_URL:
        await page.goto(PRODUCT_LIST_URL, wait_until="domcontentloaded")

    await _wait_for_products(page)
    existing_keys = existing_keys or set()

    all_products: List[Dict] = []
    for page_index in range(SCRAPE_MAX_PAGES):
        products = await _extract_products(page)
        fresh_products = []
        for product in products:
            url_key = f"url:{product['product_url']}" if product.get("product_url") else None
            name_key = f"name:{product['name']}" if product.get("name") else None
            if (url_key and url_key in existing_keys) or (name_key and name_key in existing_keys):
                continue
            fresh_products.append(product)
            if url_key:
                existing_keys.add(url_key)
            if name_key:
                existing_keys.add(name_key)

        logger.info(
            "Scraped %s products from page %s, %s new after checkpoint filter",
            len(products),
            page_index + 1,
            len(fresh_products),
        )
        all_products.extend(fresh_products)
        if SCRAPE_BATCH_SIZE and len(all_products) >= SCRAPE_BATCH_SIZE:
            logger.info("Reached scrape batch size limit (%s).", SCRAPE_BATCH_SIZE)
            break

        moved = await _go_to_next_page(page)
        if not moved:
            break
        await _wait_for_products(page)

    deduped: List[Dict] = []
    seen = set()
    for product in all_products:
        key = product.get("product_url") or product.get("name") or product.get("raw_text")
        if key in seen:
            continue
        seen.add(key)
        deduped.append(product)

    logger.info("Total unique products scraped: %s", len(deduped))
    return deduped
