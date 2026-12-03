"""Real client in a browser: app icons, disk/battery row, album art, 2-hour Pomodoro layout, evidence sheet,
idle dim overlay, meeting label on the Mic key."""
from __future__ import annotations

import asyncio
import json
import time

import aiohttp
import pytest

from conftest import PNG_1PX, base, pair, run

pytest.importorskip("playwright.sync_api")


def _wait(page, cond, secs):
    end = time.monotonic() + secs
    while time.monotonic() < end:
        if cond():
            return
        page.wait_for_timeout(150)
    raise AssertionError("condition not met")


def _token(server):
    async def tok():
        async with aiohttp.ClientSession() as s:
            return await pair(server, s)
    return run(tok())


def _open(p, server, token, w, h, clock=False):
    b = p.chromium.launch(args=["--ignore-certificate-errors"])
    ctx = b.new_context(viewport={"width": w, "height": h}, ignore_https_errors=True)
    ctx.add_cookies([{"name": "__Host-loadout", "value": token, "url": base(server) + "/",
                      "secure": True, "httpOnly": True, "sameSite": "Strict"}])
    page = ctx.new_page()
    if clock:
        page.clock.install()
    errs: list[str] = []
    page.on("pageerror", lambda e: errs.append(str(e)))
    page.goto(base(server) + "/")
    return b, page, errs


@pytest.mark.parametrize("w,h", [(844, 390), (740, 360)])
def test_batch3_ui(server, w, h):
    asyncio.run_coroutine_threadsafe(server._refresh_icons(), server.loop).result(10)
    server.fake.np_art = PNG_1PX
    server.fake.np_title = "Track with art"
    server.telemetry.sys.update({"disk": 63, "disk_free": 210, "bat": 18, "plug": False, "bat_left": 5400})
    server.store.update_pomodoro({"focus": 120, "short": 5, "long": 15, "rounds": 4, "auto": False})
    server.pomo.settings_changed()
    token = _token(server)
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b, page, errs = _open(p, server, token, w, h)
        _wait(page, lambda: page.locator("#ovl.show").count() == 0 and page.locator(".key:not(.empty)").count() > 0, 15)
        # real icon on the Terminal app key (fake platform renders one for every app path)
        _wait(page, lambda: page.locator(".key img.ki").count() >= 1, 8)
        # disk + battery
        _wait(page, lambda: page.inner_text("#dk") == "63%", 5)
        assert page.inner_text("#df") == "210 GB" and page.inner_text("#bt").startswith("18%")
        # album art
        _wait(page, lambda: page.locator("#w-np.hasart #art img").count() == 1, 6)
        # 2-hour focus renders h:mm:ss without overlapping the play ring
        _wait(page, lambda: page.inner_text("#pTime") == "2:00:00", 5)
        geo = page.evaluate("""()=>{const t=document.getElementById('pTime').getBoundingClientRect(),
            g=document.querySelector('.pgo').getBoundingClientRect(),c=document.getElementById('col');
            return {overlap:t.right>g.left, overflow:c.scrollHeight>c.clientHeight+1}}""")
        assert not geo["overlap"] and not geo["overflow"], geo
        page.screenshot(path=f"/tmp/b3_main_{w}x{h}.png")
        # Customize shows the new choices
        page.click("#cz")
        opts = page.eval_on_selector_all("#pset select[data-p=focus] option", "o=>o.map(x=>x.textContent)")
        assert opts == ["25 min", "30 min", "1 hr", "2 hrs"], opts
        assert page.locator("#sAwake.on").count() == 1 and page.locator("#sDim button.sel").inner_text() == "2 min"
        page.screenshot(path=f"/tmp/b3_cust_{w}x{h}.png")
        page.click("#custDone")
        # Evidence key on page 2 -> sheet -> capture with note
        page.click(".tab[data-i='1']")
        page.wait_for_timeout(500)
        page.locator(".page").nth(1).locator(".key", has_text="Evidence").click()
        _wait(page, lambda: page.locator("#evs.show").count() == 1, 3)
        page.fill("#evNote", "IDOR on /api/users/2 <script>alert(1)</script>")
        page.screenshot(path=f"/tmp/b3_ev_{w}x{h}.png")
        page.click("#evGo")
        _wait(page, lambda: any((server.dir / "evidence").glob("*.md")) if (server.dir / "evidence").exists() else False, 8)
        md = next((server.dir / "evidence").glob("*.md")).read_text()
        assert "IDOR on /api/users/2 <script>" in md and "```text" in md
        # meeting label on the Mic key
        class M:
            def state(self): return {"app": "Teams", "muted": True}
            def teams_needs_pairing(self): return False
            async def start(self): ...
            async def stop(self): ...
        server.meetings = M()
        server.mark_changed()
        page.click(".tab[data-i='0']")
        _wait(page, lambda: "Teams · Muted" in page.inner_text("#pages"), 6)
        assert errs == [], errs
        b.close()


def test_idle_dim_overlay(server):
    token = _token(server)
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b, page, errs = _open(p, server, token, 844, 390, clock=True)
        _wait(page, lambda: page.locator("#ovl.show").count() == 0 and page.locator(".key:not(.empty)").count() > 0, 15)
        assert page.locator("#dimOv.show").count() == 0
        page.clock.fast_forward("02:05")  # default: dim after 2 idle minutes
        _wait(page, lambda: page.locator("#dimOv.show").count() == 1, 5)
        page.screenshot(path="/tmp/b3_dim.png")
        page.click("#dimOv")
        assert page.locator("#dimOv.show").count() == 0
        assert errs == [], errs
        b.close()
