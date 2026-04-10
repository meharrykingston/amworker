import asyncio
import logging
import os
import re
from datetime import datetime

from openpyxl import Workbook
from playwright.async_api import async_playwright

from .config import PRODUCT_LIST_URL, STORAGE_STATE_PATH
from .main import _attempt_configured_login, _setup_logger
from .memory import Memory
EXPORT_PATH = "data/thyrocareworker/exports"
PRICE_RE = re.compile(r"(?:rs\.?|inr|mrp|₹)?\s*([0-9][0-9,]*\.?[0-9]*)", re.I)


def _build_output_path() -> str:
    os.makedirs(EXPORT_PATH, exist_ok=True)
    ts = datetime.utcnow().strftime("%Y%m%d_%H%M%S")
    return os.path.join(EXPORT_PATH, f"thyrocare_products_{ts}.xlsx")


def _write_excel(products, output_path: str, logger: logging.Logger):
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Thyrocare Tests"
    headers = [
        "name",
        "mrp_price",
        "selling_price",
        "currency",
        "tests_count",
        "booked_count",
        "incentive",
        "product_url",
        "source_url",
        "raw_text",
    ]
    sheet.append(headers)
    for product in products:
        sheet.append(
            [
                product.get("name"),
                product.get("mrp_price"),
                product.get("selling_price"),
                product.get("currency"),
                product.get("tests_count"),
                product.get("booked_count"),
                product.get("incentive"),
                product.get("product_url"),
                product.get("source_url"),
                product.get("raw_text"),
            ]
        )

    for column_cells in sheet.columns:
        values = [str(cell.value) for cell in column_cells if cell.value is not None]
        max_len = max((len(value) for value in values), default=10)
        sheet.column_dimensions[column_cells[0].column_letter].width = min(max(max_len + 2, 12), 60)

    workbook.save(output_path)
    logger.info("Saved Excel export to %s", output_path)


def _normalize_price(raw_value):
    if not raw_value:
        return None
    raw_value = str(raw_value).replace(",", "").strip()
    try:
        return float(raw_value)
    except Exception:
        return None


async def _fast_scroll_extract_products(page, logger: logging.Logger):
    logger.info("Waiting for visible product actions on the Thyrocare page.")
    ready = False
    for selector in ["text=Add To Cart", "text=Remove", ".products-box", ".cart-box"]:
        try:
            await page.locator(selector).first.wait_for(state="visible", timeout=4000)
            ready = True
            logger.info("Export readiness detected via selector: %s", selector)
            break
        except Exception:
            continue
    if not ready:
        logger.warning("Export did not find the usual product selectors quickly; continuing with best-effort DOM scan.")
    collected = []
    seen = set()
    viewport_height = await page.evaluate("() => window.innerHeight || document.documentElement.clientHeight || 900")
    total_height = await page.evaluate("() => Math.max(document.body.scrollHeight, document.documentElement.scrollHeight)")
    offset = 0
    step = max(int(viewport_height) - 180, 300)

    while True:
        logger.info("Export scrolling at offset %s of approx %s", offset, total_height)
        await page.evaluate("(y) => window.scrollTo(0, y)", offset)
        await page.wait_for_timeout(350)
        batch = await page.evaluate(
            """() => {
                const normalize = (value) => (value || '').replace(/\\s+/g, ' ').trim();
                const nodes = Array.from(document.querySelectorAll('.products-box, .cart-box, .col-md-3'));
                return nodes.map(node => {
                    const text = normalize(node.innerText || '');
                    if (!text) return null;
                    const lower = text.toLowerCase();
                    if (!lower.includes('add to cart') && !lower.includes('remove')) return null;
                    const links = Array.from(node.querySelectorAll('a[href]')).map(a => a.getAttribute('href')).filter(Boolean);
                    return { text, links };
                }).filter(Boolean);
            }"""
        )
        for item in batch:
            raw_text = item["text"]
            key = raw_text[:220]
            if key in seen:
                continue
            seen.add(key)

            lines = [line.strip() for line in raw_text.split("\n") if line.strip()]
            name = None
            for line in lines:
                lower = line.lower()
                if any(token in lower for token in ["add to cart", "remove", "incentive", "booked", "tests"]):
                    continue
                if len(line) >= 5:
                    name = line
                    break
            if not name:
                continue

            price_matches = PRICE_RE.findall(raw_text)
            price = _normalize_price(price_matches[-1]) if price_matches else None
            tests_match = re.search(r"([0-9,]+)\s+Tests?", raw_text, re.I)
            booked_match = re.search(r"([0-9,]+)\s+booked", raw_text, re.I)
            incentive_match = re.search(r"Incentive\s*₹?\s*([0-9,]+(?:\.[0-9]+)?)", raw_text, re.I)
            product_url = next((href for href in item.get("links", []) if href and not href.startswith("mailto:")), None)

            collected.append(
                {
                    "name": name,
                    "mrp_price": price,
                    "selling_price": round(price * 1.10, 2) if price is not None else None,
                    "currency": "INR" if price is not None else None,
                    "tests_count": int(tests_match.group(1).replace(",", "")) if tests_match else None,
                    "booked_count": int(booked_match.group(1).replace(",", "")) if booked_match else None,
                    "incentive": _normalize_price(incentive_match.group(1)) if incentive_match else None,
                    "product_url": product_url,
                    "source_url": page.url,
                    "raw_text": raw_text,
                }
            )

        current_scroll = await page.evaluate("() => window.scrollY")
        if current_scroll + viewport_height >= total_height:
            break
        offset += step
        total_height = await page.evaluate("() => Math.max(document.body.scrollHeight, document.documentElement.scrollHeight)")

    logger.info("Fast export collected %s unique products.", len(collected))
    return collected


async def _single_pass_extract_products(page, logger: logging.Logger):
    logger.info("Attempting one-pass DOM extraction for Thyrocare products.")
    batch = await page.evaluate(
        """() => {
            const normalize = (value) => (value || '').replace(/\\s+/g, ' ').trim();
            const buttons = Array.from(document.querySelectorAll('button[id^="Bookbtn_"], button[id^="Deletebtn_"], a[id^="Bookbtn_"], a[id^="Deletebtn_"]'));
            const cards = [];
            const seen = new Set();
            for (const btn of buttons) {
                const node = btn.closest('.col-md-3, .col-sm-6, .col-xs-12, .products-box, .cart-box');
                if (!node) continue;
                const text = normalize(node.innerText || '');
                if (!text) continue;
                const lower = text.toLowerCase();
                if (!lower.includes('add to cart') && !lower.includes('remove')) continue;
                const links = Array.from(node.querySelectorAll('a[href]')).map(a => a.getAttribute('href')).filter(Boolean);
                const key = text.slice(0, 220);
                if (seen.has(key)) continue;
                seen.add(key);
                cards.push({ text, links });
            }
            return cards;
        }"""
    )
    collected = []
    seen = set()
    for item in batch:
        raw_text = item["text"]
        key = raw_text[:220]
        if key in seen:
            continue
        seen.add(key)

        lines = [line.strip() for line in raw_text.split("\n") if line.strip()]
        name = None
        for line in lines:
            lower = line.lower()
            if any(token in lower for token in ["add to cart", "remove", "incentive", "booked", "tests"]):
                continue
            if len(line) >= 5:
                name = line
                break
        if not name:
            continue

        price_matches = PRICE_RE.findall(raw_text)
        price = _normalize_price(price_matches[-1]) if price_matches else None
        tests_match = re.search(r"([0-9,]+)\s+Tests?", raw_text, re.I)
        booked_match = re.search(r"([0-9,]+)\s+booked", raw_text, re.I)
        incentive_match = re.search(r"Incentive\s*₹?\s*([0-9,]+(?:\.[0-9]+)?)", raw_text, re.I)
        product_url = next((href for href in item.get("links", []) if href and not href.startswith("mailto:")), None)
        collected.append(
            {
                "name": name,
                "mrp_price": price,
                "selling_price": round(price * 1.10, 2) if price is not None else None,
                "currency": "INR" if price is not None else None,
                "tests_count": int(tests_match.group(1).replace(",", "")) if tests_match else None,
                "booked_count": int(booked_match.group(1).replace(",", "")) if booked_match else None,
                "incentive": _normalize_price(incentive_match.group(1)) if incentive_match else None,
                "product_url": product_url,
                "source_url": page.url,
                "raw_text": raw_text,
            }
        )
    logger.info("One-pass DOM extraction collected %s products.", len(collected))
    return collected


async def export_products_excel():
    logger = _setup_logger()
    logger.info("Starting Thyrocare Excel export.")
    memory = Memory()

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        context_kwargs = {}
        if os.path.exists(STORAGE_STATE_PATH):
            context_kwargs["storage_state"] = STORAGE_STATE_PATH
            logger.info("Loading persisted session state from %s", STORAGE_STATE_PATH)
        context = await browser.new_context(**context_kwargs)
        page = await context.new_page()
        try:
            logger.info("Opening Thyrocare product list for Excel export: %s", PRODUCT_LIST_URL)
            await page.goto(PRODUCT_LIST_URL, wait_until="domcontentloaded")
            logger.info("Export page opened at URL: %s", page.url)
            if not await memory.detect_login_success(page):
                logger.info("Export session not authenticated yet; attempting configured login.")
                await _attempt_configured_login(page, logger)
            if not await memory.detect_login_success(page):
                logger.warning("Authenticated session was not confirmed for export.")
                return 1
            logger.info("Authenticated session confirmed for export at URL: %s", page.url)

            products = await _single_pass_extract_products(page, logger)
            if len(products) < 50:
                logger.info("One-pass extraction looked too small; falling back to fast scroll export.")
                products = await _fast_scroll_extract_products(page, logger)
            if not products:
                logger.warning("No products were extracted from the Thyrocare product page.")
                return 2

            output_path = _build_output_path()
            await asyncio.to_thread(_write_excel, products, output_path, logger)
            await context.storage_state(path=STORAGE_STATE_PATH)
            logger.info("Excel export complete with %s products.", len(products))
            return 0
        finally:
            await browser.close()


def main():
    raise SystemExit(asyncio.run(export_products_excel()))


if __name__ == "__main__":
    main()
