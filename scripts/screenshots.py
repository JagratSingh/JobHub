"""Screenshot every screen in light and dark mode into data/screenshots/.

    docker exec jobhub python scripts/screenshots.py
"""
import asyncio
import os
from pathlib import Path

from playwright.async_api import async_playwright

BASE = os.environ.get("JOBHUB_URL", "http://127.0.0.1:8000")
OUT = Path(os.environ.get("JOBHUB_DATA", "data")) / "screenshots"
SCREENS = [("today", True), ("queue", True), ("jobs", False), ("side", True), ("tracker", False), ("resume", True), ("details", True), ("settings", True)]


async def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    async with async_playwright() as pw:
        browser = await pw.chromium.launch()
        for theme in ("light", "dark"):
            context = await browser.new_context(viewport={"width": 1440, "height": 900}, color_scheme=theme,
                                                reduced_motion="reduce")
            await context.add_init_script(f"try {{ localStorage.setItem('jobhub-theme', '{theme}') }} catch (e) {{}}")
            page = await context.new_page()
            for name, full in SCREENS:
                await page.goto(f"{BASE}/{name}", wait_until="networkidle")
                await page.wait_for_timeout(900)
                path = OUT / f"{name}-{theme}.png"
                await page.screenshot(path=str(path), full_page=full)
                print(path)
            await context.close()
        await browser.close()


if __name__ == "__main__":
    asyncio.run(main())
