import asyncio
import logging
from typing import Dict

from .human_mouse import human_click
from .human_typing import human_type


async def click(page, x: int, y: int):
    await human_click(page, x, y)


async def type_text(page, text: str):
    await human_type(page, text)


async def scroll(page, amount: int):
    remaining = int(amount)
    direction = 1 if remaining >= 0 else -1
    remaining = abs(remaining)
    while remaining > 0:
        step = min(remaining, 180)
        await page.mouse.wheel(0, direction * step)
        remaining -= step
        await asyncio.sleep(0.05)


async def execute_action(page, action: Dict, logger: logging.Logger):
    if not action or "action" not in action:
        logger.info("No action provided.")
        return

    kind = action.get("action")

    try:
        if kind == "click":
            if "locator" in action:
                locator = action["locator"]
                await locator.first.hover()
                await asyncio.sleep(0.1)
                await locator.first.click()
            else:
                await click(page, int(action.get("x", 0)), int(action.get("y", 0)))
        elif kind == "type":
            if "locator" in action:
                locator = action["locator"]
                await locator.first.click()
                await asyncio.sleep(0.1)
            await type_text(page, action.get("text", ""))
        elif kind == "focus":
            if "locator" in action:
                locator = action["locator"]
                await locator.first.click()
                await asyncio.sleep(0.1)
        elif kind == "scroll":
            await scroll(page, int(action.get("amount", 0)))
        elif kind == "noop":
            logger.info("No-op action.")
        else:
            logger.warning("Unknown action: %s", kind)
    except Exception as exc:
        logger.exception("Failed to execute action %s: %s", kind, exc)
