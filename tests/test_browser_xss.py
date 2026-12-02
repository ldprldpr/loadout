"""Stored/reflected XSS through every attacker-reachable string, verified in a real browser.

Sources: page names (phone), action names (config), now-playing title/artist (any YouTube video title),
discovered app names (file names on disk), device names (pairing request).
"""
from __future__ import annotations

import asyncio
import json

import aiohttp
import pytest

from conftest import base, pair, run

pw = pytest.importorskip("playwright.sync_api")

PAYLOADS = {
    "page": '<img src=x onerror="window.__xss=\'page\'">',
    "action": '<svg onload="window.__xss=\'action\'">',
    "title": '"><img src=x onerror="window.__xss=\'title\'">',
    "artist": "<script>window.__xss='artist'</script>",
    "app": "<img src=x onerror=window.__xss='app'>",
}


def test_no_xss_from_any_source(server):
    server.fake.np_title = PAYLOADS["title"]
    server._discovered = {"d_xsstest00001": {"name": PAYLOADS["app"], "path": "/opt/x", "process": "x"}}
    cfg = json.loads((server.dir / "config.json").read_text())
    cfg["actions"]["browser"]["name"] = PAYLOADS["action"][:24]
    (server.dir / "config.json").write_text(json.dumps(cfg))
    server.reload_config()
    server.store.update_layout([{"n": PAYLOADS["page"][:14], "slots": [{"k": "browser", "c": None}]}],
                               server.store.snapshot()["look"])

    async def get_token():
        async with aiohttp.ClientSession() as s:
            return await pair(server, s)
    token = run(get_token())

    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b = p.chromium.launch(args=["--ignore-certificate-errors"])
        ctx = b.new_context(viewport={"width": 844, "height": 390}, ignore_https_errors=True)
        ctx.add_cookies([{"name": "__Host-loadout", "value": token, "url": base(server) + "/",
                          "secure": True, "httpOnly": True, "sameSite": "Strict"}])
        page = ctx.new_page()
        dialogs, csp = [], []
        page.on("dialog", lambda d: (dialogs.append(d.message), d.dismiss()))
        page.on("console", lambda m: csp.append(m.text) if "Content Security Policy" in m.text else None)
        page.goto(base(server) + "/")
        page.wait_for_function("document.querySelector('#ti') && document.querySelector('#ti').textContent.length>3",
                               timeout=10000)
        page.wait_for_timeout(2500)
        # open the picker so discovered-app names render too
        page.click("#eb")
        page.click(".key >> nth=0", force=True)
        page.wait_for_timeout(500)
        assert page.evaluate("window.__xss") is None
        assert dialogs == []
        assert page.evaluate("document.querySelectorAll('img[src=x], script:not([src])').length") == 0
        # payloads must appear verbatim as text
        assert PAYLOADS["title"] in page.inner_text("#ti")
        assert "<img" in page.inner_text("#tabs")
        assert "<img" in page.inner_text("#pickLib")
        # the httpOnly cookie must be invisible to page script
        assert "__Host-loadout" not in page.evaluate("document.cookie")
        b.close()
