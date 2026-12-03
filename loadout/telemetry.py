"""Background collectors. Every value sent to the phone is length-limited plain data."""
from __future__ import annotations

import asyncio
import hashlib
import ipaddress
import json
import os
import sys
import time
from typing import Any, Callable
from urllib.parse import urlsplit

import aiohttp
import psutil

from .actions import LiveState
from .config import ConfigStore
from .platforms.base import Platform, run

MAX_BODY = 64 * 1024
MAX_ART = 2 * 1024 * 1024
ART_HOSTS = {"i.scdn.co"}  # Spotify's artwork CDN: the only remote artwork host ever fetched


def sniff_image(b: bytes) -> str | None:
    """Content type from magic bytes; anything else is refused (never served as HTML/SVG)."""
    if b.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if b.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if len(b) > 12 and b[:4] == b"RIFF" and b[8:12] == b"WEBP":
        return "image/webp"
    if b[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    return None


def disk_root() -> str:
    if sys.platform == "win32":
        return os.environ.get("SystemDrive", "C:") + "\\"
    if sys.platform == "darwin" and os.path.isdir("/System/Volumes/Data"):
        return "/System/Volumes/Data"  # the APFS data volume holds the user's files
    return "/"
WMO = {0: "sun", 1: "sun", 2: "cloud", 3: "cloud", 45: "fog", 48: "fog"}


def _wmo_icon(code: int) -> str:
    if code in WMO:
        return WMO[code]
    if 51 <= code <= 67 or 80 <= code <= 82:
        return "rain"
    if 71 <= code <= 77 or 85 <= code <= 86:
        return "snow"
    if code >= 95:
        return "storm"
    return "cloud"


class Telemetry:
    def __init__(self, store: ConfigStore, plat: Platform, state: LiveState, changed: Callable[[], None]) -> None:
        self.store, self.plat, self.state, self.changed = store, plat, state, changed
        self.sys: dict[str, Any] = {}
        self.net: dict[str, Any] = {"ssid": None, "signal": None, "lat": None, "ip": None, "cc": None,
                                    "org": None, "vpn": False, "leak": False, "vpn_if": None}
        self.weather: dict[str, Any] | None = None
        self.np: dict[str, Any] | None = None
        self.art: dict[str, tuple[bytes, str]] = {}  # sha256[:16] -> (bytes, content-type); last few only
        self._art_key: tuple[str, str] | None = None
        self._art_id: str | None = None
        self._ip_due = 0.0
        self._vpn_prev: bool | None = None
        self._tasks: list[asyncio.Task[None]] = []
        self._http: aiohttp.ClientSession | None = None

    def snapshot(self) -> dict[str, Any]:
        return {"sys": self.sys, "net": self.net, "weather": self.weather, "np": self.np}

    async def start(self) -> None:
        self._http = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=8),
                                           headers={"User-Agent": "Loadout/1.0"})
        for coro in (self._fast(), self._slow(), self._net(), self._ip(), self._weather(), self._media()):
            self._tasks.append(asyncio.create_task(self._guard(coro)))

    async def stop(self) -> None:
        for t in self._tasks:
            t.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        self._tasks.clear()
        if self._http:
            await self._http.close()

    async def _guard(self, coro: Any) -> None:
        try:
            await coro
        except asyncio.CancelledError:
            raise

    # ---------------------------------------------------------------- loops
    async def _fast(self) -> None:
        while True:
            try:
                cpu, ram = await asyncio.to_thread(self.plat.cpu_ram)
                names = await asyncio.to_thread(self.plat.running_names)
                cfg = self.store.snapshot()
                running = set()
                for aid, a in cfg["actions"].items():
                    if a["type"] != "app":
                        continue
                    proc = (a.get("process") or os.path.basename(a.get("path", ""))).lower()
                    if proc and not proc.endswith((".lnk", ".app")) and proc in names:
                        running.add(aid)
                self.state.running = running
                self.sys.update({"cpu": round(cpu), "ram": round(ram)})
            except Exception:  # noqa: BLE001 - telemetry must never kill the server
                pass
            await asyncio.sleep(2)

    async def _slow(self) -> None:
        while True:
            cfg = self.store.snapshot()
            try:
                cpu_t, gpu_t = await asyncio.to_thread(self.plat.temps, cfg)
                self.sys.update({"cpu_t": _r(cpu_t), "gpu_t": _r(gpu_t)})
            except Exception:  # noqa: BLE001
                pass
            try:
                self.sys.update(await asyncio.to_thread(disk_battery))
            except Exception:  # noqa: BLE001
                pass
            # toggle truth from the OS (so keys show real state even if changed outside Loadout)
            for aid, a in cfg["actions"].items():
                if a["type"] != "toggle":
                    continue
                try:
                    if a["kind"] == "mic":
                        v = await asyncio.to_thread(self.plat.mic_muted)
                        if v is not None:
                            self.state.toggles[aid] = v
                    elif a["kind"] == "custom":
                        cp = await asyncio.to_thread(run, a["status"], 10)
                        self.state.toggles[aid] = cp.returncode == 0
                    elif a["kind"] == "vpn":
                        self.state.toggles[aid] = bool(self.net.get("vpn"))
                except Exception:  # noqa: BLE001
                    continue
            self.changed()
            await asyncio.sleep(5)

    async def _net(self) -> None:
        while True:
            try:
                w = await asyncio.to_thread(self.plat.wifi)
                gw = await asyncio.to_thread(self.plat.gateway)
                lat = await asyncio.to_thread(self.plat.ping_ms, gw) if gw else None
                cfg = self.store.snapshot()
                if cfg["vpn"]["interfaces"]:
                    up_iface = await asyncio.to_thread(self.plat.iface_up, cfg["vpn"]["interfaces"])
                    vpn_if = next(iter(cfg["vpn"]["interfaces"])) if up_iface else None
                else:  # no names configured: detect any active VPN tunnel automatically
                    up_iface, vpn_if = await asyncio.to_thread(self.plat.vpn_auto)
                self.net["vpn_if"] = vpn_if
                self.net.update({"ssid": w.get("ssid"), "signal": w.get("signal"),
                                 "lat": round(lat) if lat is not None else None})
                self._eval_vpn(cfg, up_iface)
            except Exception:  # noqa: BLE001
                pass
            await asyncio.sleep(5)

    def _eval_vpn(self, cfg: dict[str, Any], up_iface: bool) -> None:
        cidrs = [ipaddress.ip_network(c) for c in cfg["vpn"]["expected_egress_cidrs"]]
        ip = self.net.get("ip")
        egress_ok = None
        if cidrs and ip:
            try:
                egress_ok = any(ipaddress.ip_address(ip) in n for n in cidrs)
            except ValueError:
                egress_ok = None
        if cidrs:
            vpn = bool(egress_ok)
            leak = up_iface and egress_ok is False  # tunnel up but traffic not leaving via it
        else:
            vpn, leak = up_iface, False
        self.net.update({"vpn": vpn, "leak": leak})
        if self._vpn_prev is not None and vpn != self._vpn_prev:
            self._ip_due = 0  # re-check public IP right away when VPN state flips
        self._vpn_prev = vpn

    async def _ip(self) -> None:
        while True:
            cfg = self.store.snapshot()["integrations"]["public_ip"]
            if cfg["enabled"] and time.monotonic() >= self._ip_due and self._http:
                try:
                    async with self._http.get(cfg["url"], allow_redirects=False) as r:
                        if r.status == 200:
                            d = json.loads(await r.content.read(MAX_BODY))
                            ip = str(ipaddress.ip_address(str(d.get("ip", "")).strip()))
                            cc = str(d.get("country", ""))[:2].upper()
                            org = str(d.get("org", ""))[:48]
                            self.net.update({"ip": ip, "cc": cc if cc.isalpha() else "", "org": org})
                except (aiohttp.ClientError, asyncio.TimeoutError, ValueError, TypeError, AttributeError):
                    pass
                self._ip_due = time.monotonic() + cfg["interval_s"]
            await asyncio.sleep(3)

    async def _weather(self) -> None:
        while True:
            cfg = self.store.snapshot()["integrations"]["weather"]
            if cfg["enabled"] and self._http:
                url = ("https://api.open-meteo.com/v1/forecast"
                       f"?latitude={cfg['lat']:.4f}&longitude={cfg['lon']:.4f}&current=temperature_2m,weather_code")
                try:
                    async with self._http.get(url, allow_redirects=False) as r:
                        if r.status == 200:
                            d = json.loads(await r.content.read(MAX_BODY)).get("current", {})
                            self.weather = {"t": round(float(d["temperature_2m"])),
                                            "icon": _wmo_icon(int(d["weather_code"])), "label": cfg["label"]}
                except (aiohttp.ClientError, asyncio.TimeoutError, ValueError, TypeError, KeyError):
                    pass
            await asyncio.sleep(900)

    async def _media(self) -> None:
        while True:
            try:
                np = await asyncio.wait_for(self.plat.now_playing(), timeout=8)
                clean = _clean_np(np)
                if clean and np:
                    clean["art"] = await self._artwork(np, clean)
                self.np = clean
            except Exception:  # noqa: BLE001
                self.np = None
            await asyncio.sleep(1.5)

    def store_art(self, data: Any) -> str | None:
        if not isinstance(data, (bytes, bytearray)) or not 0 < len(data) <= MAX_ART:
            return None
        ctype = sniff_image(bytes(data))
        if not ctype:
            return None
        h = hashlib.sha256(data).hexdigest()[:16]
        self.art[h] = (bytes(data), ctype)
        while len(self.art) > 4:
            self.art.pop(next(iter(self.art)))
        return h

    async def _artwork(self, raw: dict[str, Any], clean: dict[str, Any]) -> str | None:
        """Artwork is looked up once per track; the phone fetches it from /art/<id> (paired devices only)."""
        key = (clean["title"], clean["artist"])
        if key == self._art_key:
            return self._art_id
        art_id = self.store_art(raw.get("art"))
        if art_id is None and raw.get("art") is None and raw.get("art_url") and self._http:
            art_id = await self._fetch_art(str(raw["art_url"]))
        if art_id is None and raw.get("art_pending"):
            return None  # platform will deliver artwork on a later poll; don't cache the miss
        self._art_key, self._art_id = key, art_id
        return art_id

    async def _fetch_art(self, url: str) -> str | None:
        u = urlsplit(url)
        if u.scheme != "https" or u.hostname not in ART_HOSTS or u.port not in (None, 443) or self._http is None:
            return None
        try:
            async with self._http.get(url, allow_redirects=False) as r:
                if r.status != 200:
                    return None
                return self.store_art(await r.content.read(MAX_ART + 1))
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
            return None


def disk_battery() -> dict[str, Any]:
    out: dict[str, Any] = {}
    try:
        du = psutil.disk_usage(disk_root())
        out.update({"disk": round(du.percent), "disk_free": round(du.free / 1e9)})
    except OSError:
        pass
    try:
        b = psutil.sensors_battery()
    except (AttributeError, OSError, RuntimeError):
        b = None
    if b is not None and b.percent is not None:
        left = b.secsleft if isinstance(b.secsleft, int) and 0 < b.secsleft < 48 * 3600 else None
        out.update({"bat": round(b.percent), "plug": bool(b.power_plugged), "bat_left": left})
    else:
        out.update({"bat": None, "plug": None, "bat_left": None})
    return out


def _r(v: float | None) -> int | None:
    return round(v) if isinstance(v, (int, float)) else None


def _clean_np(np: dict[str, Any] | None) -> dict[str, Any] | None:
    if not np or not np.get("title"):
        return None
    return {"title": str(np["title"])[:120], "artist": str(np.get("artist", ""))[:120],
            "app": str(np.get("app", ""))[:24], "pos": max(0, int(np.get("pos") or 0)),
            "dur": max(0, int(np.get("dur") or 0)), "playing": bool(np.get("playing")),
            "sources": [str(s)[:24] for s in (np.get("sources") or [])][:5]}
