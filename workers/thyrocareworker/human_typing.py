import asyncio
import random
import string

from .config import (
    MAX_TYPING_DELAY,
    MIN_TYPING_DELAY,
    THINK_PAUSE_MAX,
    THINK_PAUSE_MIN,
    THINK_PAUSE_PROBABILITY,
    TYPO_PROBABILITY,
    WORD_PAUSE_MAX,
    WORD_PAUSE_MIN,
    WORD_PAUSE_PROBABILITY,
)


def _random_typo_char(original_char: str) -> str:
    if original_char and original_char.lower() in string.ascii_lowercase:
        return random.choice(string.ascii_lowercase)
    return random.choice(string.ascii_lowercase)


async def _short_pause():
    await asyncio.sleep(random.uniform(MIN_TYPING_DELAY, MAX_TYPING_DELAY))


async def _word_pause():
    await asyncio.sleep(random.uniform(WORD_PAUSE_MIN, WORD_PAUSE_MAX))


async def _think_pause():
    await asyncio.sleep(random.uniform(THINK_PAUSE_MIN, THINK_PAUSE_MAX))


async def human_type(page, text: str, typo_probability: float = None):
    typo_probability = TYPO_PROBABILITY if typo_probability is None else typo_probability

    for index, char in enumerate(text):
        # Natural hesitation before continuing a word or chunk.
        if index > 0 and random.random() < THINK_PAUSE_PROBABILITY:
            await _think_pause()

        if random.random() < typo_probability:
            typo_char = _random_typo_char(char)
            await page.keyboard.type(typo_char)
            await _short_pause()
            await page.keyboard.press("Backspace")
            await _short_pause()

        await page.keyboard.type(char)
        await _short_pause()

        if char in {" ", "@", ".", "-", "_"} and random.random() < WORD_PAUSE_PROBABILITY:
            await _word_pause()
