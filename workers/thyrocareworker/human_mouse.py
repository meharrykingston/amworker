import asyncio
import random


async def human_move(page, x: int, y: int):
    await page.mouse.move(
        x + random.randint(-5, 5),
        y + random.randint(-5, 5),
        steps=random.randint(8, 20),
    )


async def human_click(page, x: int, y: int):
    await human_move(page, x, y)
    await asyncio.sleep(random.uniform(0.05, 0.2))
    await page.mouse.click(x, y, delay=random.randint(40, 140))
