import os
import asyncio
from datetime import datetime

from .config import PRODUCT_SCROLL_OVERLAP, PRODUCT_SEGMENT_LIMIT, SCREENSHOT_PATH


def _ensure_dir(path: str):
    os.makedirs(path, exist_ok=True)


async def capture_screenshot(page, prefix: str = "screen", session_dir: str = None) -> str:
    base_dir = session_dir or SCREENSHOT_PATH
    _ensure_dir(base_dir)
    ts = datetime.utcnow().strftime("%Y%m%d_%H%M%S_%f")
    filename = f"{prefix}_{ts}.png"
    path = os.path.join(base_dir, filename)
    await page.screenshot(path=path, full_page=True)
    return path


async def capture_viewport_screenshot(page, prefix: str = "viewport", session_dir: str = None) -> str:
    base_dir = session_dir or SCREENSHOT_PATH
    _ensure_dir(base_dir)
    ts = datetime.utcnow().strftime("%Y%m%d_%H%M%S_%f")
    filename = f"{prefix}_{ts}.png"
    path = os.path.join(base_dir, filename)
    await page.screenshot(path=path, full_page=False)
    return path


async def capture_scrolled_screenshots(page, prefix: str = "segment", session_dir: str = None) -> list[str]:
    base_dir = session_dir or SCREENSHOT_PATH
    _ensure_dir(base_dir)

    viewport = page.viewport_size or {"width": 1440, "height": 900}
    viewport_height = max(int(viewport.get("height", 900)), 400)
    total_height = await page.evaluate("() => Math.max(document.body.scrollHeight, document.documentElement.scrollHeight)")
    step = max(viewport_height - PRODUCT_SCROLL_OVERLAP, 200)

    paths = []
    seen_offsets = set()
    offset = 0
    segment_index = 0

    while offset < total_height and segment_index < PRODUCT_SEGMENT_LIMIT:
        if offset in seen_offsets:
            break
        seen_offsets.add(offset)

        await page.evaluate("(y) => window.scrollTo(0, y)", offset)
        await asyncio.sleep(0.8)

        ts = datetime.utcnow().strftime("%Y%m%d_%H%M%S_%f")
        filename = f"{prefix}_{segment_index:03d}_{ts}.png"
        path = os.path.join(base_dir, filename)
        await page.screenshot(path=path, full_page=False)
        paths.append(path)

        current_scroll = await page.evaluate("() => window.scrollY")
        if current_scroll + viewport_height >= total_height:
            break

        offset += step
        segment_index += 1

    await page.evaluate("() => window.scrollTo(0, 0)")
    await asyncio.sleep(0.3)
    return paths
