"""Simulates iOS Safari refusing wss: the client must fall back to HTTPS polling and keep working."""
from __future__ import annotations

import aiohttp
import pytest

from conftest import base, pair, run

pytest.importorskip("playwright.sync_api")

BLOCK_WS = """
window.WebSocket = function () {           // behaves like Safari stuck in CONNECTING (never opens)
  const o = {readyState: 0, close(){}, send(){}};
  return o;
};
"""


def _wait(page, cond, secs):
    import time as _t
    end = _t.monotonic() + secs
    while _t.monotonic() < end:
        if cond():
            return
        page.wait_for_timeout(150)
    raise AssertionError("condition not met")


def test_falls_back_to_polling_when_websocket_never_opens(server):
    async def tok():
        async with aiohttp.ClientSession() as s:
            return await pair(server, s)
    token = run(tok())
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b = p.chromium.launch(args=["--ignore-certificate-errors"])
        ctx = b.new_context(viewport={"width": 844, "height": 390}, ignore_https_errors=True)
        ctx.add_cookies([{"name": "__Host-loadout", "value": token, "url": base(server) + "/",
                          "secure": True, "httpOnly": True, "sameSite": "Strict"}])
        ctx.add_init_script(BLOCK_WS)
        page = ctx.new_page()
        page.goto(base(server) + "/")
        _wait(page, lambda: page.locator("#ovl.show").count() == 0 and page.locator(".key:not(.empty)").count() > 0, 15)
        assert page.evaluate("localStorage.getItem('loadout-mode')") == "poll"
        page.click(".key:not(.empty) >> nth=0")
        page.wait_for_timeout(1500)
        assert server.fake.calls, "key press did not reach the PC through the fallback"
        # second load goes straight to polling (no 5 s wait)
        import time as _t
        t0 = _t.monotonic()
        page.reload()
        _wait(page, lambda: page.locator("#ovl.show").count() == 0 and page.locator(".key:not(.empty)").count() > 0, 10)
        assert _t.monotonic() - t0 < 4.5, "reload should skip the 5 s WebSocket wait"
        b.close()
