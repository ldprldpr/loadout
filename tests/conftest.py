"""Spins up a real Loadout server (TLS, real CA) on 127.0.0.1 with a recording fake platform.

127.0.0.0/8 is added to the CA's permitted names *for tests only* because the sandbox has no RFC 1918
interface. Production code never trusts loopback.
"""
from __future__ import annotations

import asyncio
import ipaddress
import json
import socket
import ssl
import time
from pathlib import Path
from typing import Any

import aiohttp
import pytest

from loadout import security
from loadout.platforms.base import Platform


PNG_1PX = bytes.fromhex("89504e470d0a1a0a0000000d4948445200000001000000010806000000"
                        "1f15c4890000000d49444154789c6360000002000154a24f5d0000000049454e44ae426082")


class FakePlatform(Platform):
    name = "fake"

    def __init__(self) -> None:
        super().__init__()
        self.calls: list[tuple[str, Any]] = []
        self.np_title = "Normal song"
        self.mic = False

    def discover_apps(self):
        return [{"name": "Burp Suite", "path": "/opt/burp/burp", "process": "burp"}]

    def launch_app(self, a): self.calls.append(("launch", a.get("path")))
    def open_url(self, url): self.calls.append(("url", url))
    def hotkey(self, keys): self.calls.append(("hotkey", keys))
    def lock(self): self.calls.append(("lock", None))
    def screenshot(self, d, name=None):
        self.calls.append(("shot", d))
        if name is None:
            return "x.png"
        p = Path(d) / name
        p.write_bytes(PNG_1PX)
        return str(p)

    def app_icons(self, paths, size=128):
        return {p: PNG_1PX for p in paths if "noicon" not in p}
    def close_app(self, a): self.calls.append(("close", a.get("path"))); return 1
    def mic_muted(self): return self.mic
    def set_mic_muted(self, m): self.calls.append(("mic", m)); self.mic = m
    def wifi(self): return {"ssid": "TestNet", "signal": "-50 dBm"}

    async def now_playing(self):
        return {"title": self.np_title, "artist": "<b>artist</b>", "app": "Spotify", "pos": 10, "dur": 200,
                "playing": True, "sources": ["Spotify"], "art": getattr(self, "np_art", None)}

    async def media(self, cmd, source=None):
        self.calls.append(("media", cmd))


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


@pytest.fixture()
def server(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(security, "PRIVATE_NETS", security.PRIVATE_NETS + [ipaddress.ip_network("127.0.0.0/8")])
    port = free_port()
    from loadout.config import default_config
    cfg = default_config()
    cfg["server"]["port"] = port
    cfg["server"]["trusted_networks"]["subnets"] = ["127.0.0.0/8"]  # explicit trust (no auto-trust)
    cfg["integrations"]["public_ip"]["enabled"] = False
    cfg["integrations"]["weather"]["enabled"] = False
    cfg["actions"]["danger"] = {"type": "shell", "name": "Danger", "argv": ["/bin/echo", "pwned"]}
    cfg["actions"]["needs_ok"] = {"type": "url", "name": "Needs OK", "url": "https://example.com/", "confirm": True}
    cfg["actions"]["evidence"]["dir"] = str(tmp_path / "evidence")
    cfg["actions"]["burp"] = {"type": "app", "name": "Burp", "path": "/opt/burp/burp"}
    cfg["integrations"]["meetings"] = {"teams": False, "zoom": False}
    (tmp_path / "config.json").write_text(json.dumps(cfg))
    from loadout.server import Controller
    plat = FakePlatform()
    ctl = Controller(directory=tmp_path, plat=plat, bind_ip="127.0.0.1")
    ctl.start()
    for _ in range(100):
        if ctl.running:
            break
        time.sleep(0.1)
    assert ctl.running, ctl.reason
    ctl.test_port = port  # type: ignore[attr-defined]
    ctl.fake = plat  # type: ignore[attr-defined]
    yield ctl
    ctl.shutdown()


def ssl_ctx(ctl) -> ssl.SSLContext:
    ctx = ssl.create_default_context(cafile=str(ctl.dir / "ca.crt"))
    return ctx


def base(ctl) -> str:
    return f"https://127.0.0.1:{ctl.test_port}"


def origin(ctl) -> str:
    return base(ctl)


def run(coro):
    return asyncio.run(coro)


async def pair(ctl, session: aiohttp.ClientSession) -> str:
    """Full pairing flow; returns the device cookie value."""
    code, _ = ctl.pairing.current()
    r = await session.post(base(ctl) + "/api/pair", json={"code": code, "name": "Test phone"},
                           headers={"X-Loadout": "1", "Origin": origin(ctl)}, ssl=ssl_ctx(ctl))
    j = await r.json()
    assert "pending" in j, j
    ctl.pairing.decide(j["pending"], True)
    r = await session.get(base(ctl) + "/api/pair/" + j["pending"], headers={"X-Loadout": "1"}, ssl=ssl_ctx(ctl))
    assert (await r.json())["state"] == "approved"
    return r.cookies["__Host-loadout"].value


async def ws_connect(ctl, session, token: str | None, org: str | None = None):
    headers = {"Origin": org or origin(ctl)}
    if token:
        headers["Cookie"] = f"__Host-loadout={token}"
    return await session.ws_connect(base(ctl) + "/ws", headers=headers, ssl=ssl_ctx(ctl))


async def recv_until(ws, pred, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        msg = await asyncio.wait_for(ws.receive(), timeout=max(0.1, end - time.monotonic()))
        if msg.type != aiohttp.WSMsgType.TEXT:
            return {"_closed": True, "code": ws.close_code}
        d = json.loads(msg.data)
        if pred(d):
            return d
    raise AssertionError("timeout waiting for message")
