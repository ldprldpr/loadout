"""Real client in a browser: hero card renders, Pomodoro controls work, end-of-session prompt appears."""
from __future__ import annotations

import time

import aiohttp
import pytest

from conftest import base, pair, run

pytest.importorskip("playwright.sync_api")


def _wait(page, cond, secs):
    end = time.monotonic() + secs
    while time.monotonic() < end:
        if cond():
            return
        page.wait_for_timeout(150)
    raise AssertionError("condition not met")


@pytest.mark.parametrize("w,h", [(844, 390), (740, 360)])
def test_hero_and_pomodoro(server, w, h):
    async def tok():
        async with aiohttp.ClientSession() as s:
            return await pair(server, s)
    token = run(tok())
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b = p.chromium.launch(args=["--ignore-certificate-errors"])
        ctx = b.new_context(viewport={"width": w, "height": h}, ignore_https_errors=True)
        ctx.add_cookies([{"name": "__Host-loadout", "value": token, "url": base(server) + "/",
                          "secure": True, "httpOnly": True, "sameSite": "Strict"}])
        page = ctx.new_page()
        errs = []
        page.on("pageerror", lambda e: errs.append(str(e)))
        page.goto(base(server) + "/")
        _wait(page, lambda: page.locator("#ovl.show").count() == 0 and page.locator(".key:not(.empty)").count() > 0, 15)
        page.click("#pGo")
        _wait(page, lambda: server.pomo.run, 5)
        page.wait_for_timeout(1500)
        assert page.inner_text("#pTime").startswith("24:")
        geo = page.evaluate("""()=>{const t=document.getElementById('pTime').getBoundingClientRect(),
            g=document.querySelector('.pgo').getBoundingClientRect(),c=document.getElementById('col');
            return {overlap:t.right>g.left, overflow:c.scrollHeight>c.clientHeight+1}}""")
        assert not geo["overlap"] and not geo["overflow"], geo
        server.loop.call_soon_threadsafe(setattr, server.pomo, "end", time.monotonic() - 1)
        _wait(page, lambda: page.locator("#pDone.show").count() == 1, 5)
        assert "5-minute break" in page.inner_text("#pdTitle")
        page.click("#pdGo")
        _wait(page, lambda: server.pomo.run and server.pomo.phase == "short", 5)
        page.screenshot(path=f"/tmp/real_{w}x{h}.png")
        assert errs == []
        b.close()
