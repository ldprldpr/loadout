"""HTTPS + WebSocket server and the thread-safe Controller used by the PC window.

Request pipeline (every request):
  1. Host header must be <lan-ip>:<port> or <host>.local:<port>   -> blocks DNS rebinding
  2. Remote address must be inside the LAN subnet we bound to        -> blocks routed/forwarded traffic
  3. Security headers on every response (strict CSP, no framing, no referrer)
State-changing HTTP: custom X-Loadout header + same Origin. WebSocket: same Origin + device cookie.
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import ipaddress
import json
import queue
import re
import secrets
import sys
import threading
import time
from pathlib import Path
from typing import Any

from aiohttp import WSMsgType, web

from .actions import ActionError, Executor, LiveState
from .audit import Audit
from .config import ConfigError, ConfigStore, app_dir
from .icons import IconCache
from .meetings import Meetings
from .platforms import get_platform
from .platforms.base import Platform
from .security import (DeviceStore, Pairing, TLS, TokenBucket, allowed_hosts, allowed_origins, choose_lan_ip,
                       subnet_of)
from .pomodoro import Pomodoro
from .telemetry import Telemetry

try:
    from ._build import BUILD, DATE
except ImportError:  # pragma: no cover
    BUILD, DATE = "dev", ""
try:
    from ._build import VERSION
except ImportError:  # pragma: no cover
    VERSION = "dev"

COOKIE = "__Host-loadout"
MAX_WS_MSG = 32 * 1024
MAX_SOCKETS_PER_DEVICE = 3
CSP = ("default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
       "connect-src 'self'; manifest-src 'self'; font-src 'self'; base-uri 'none'; form-action 'none'; "
       "frame-ancestors 'none'")
SEC_HEADERS = {
    "Content-Security-Policy": CSP,
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=(), payment=(), usb=()",
    "Cache-Control": "no-store",
}
STATIC = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/app.css": ("app.css", "text/css; charset=utf-8"),
    "/manifest.webmanifest": ("manifest.webmanifest", "application/manifest+json"),
    "/icon-180.png": ("icon-180.png", "image/png"),
    "/icon-512.png": ("icon-512.png", "image/png"),
    "/favicon.png": ("favicon.png", "image/png"),
}
NAME_RE = re.compile(r"[^\w .,'()\-]+", re.UNICODE)


def web_dir() -> Path:
    base = getattr(sys, "_MEIPASS", None)
    return Path(base) / "loadout" / "web" if base else Path(__file__).parent / "web"


def _kind(t: str) -> str:
    return {"app": "app", "toggle": "toggle", "macro": "macro"}.get(t, "act")


class PollClient:
    """HTTP long-poll stand-in for a WebSocket (used when a phone's browser refuses wss, e.g. iOS with a
    self-made certificate). Same auth, origin checks, rate limits, per-device cap and revocation."""

    def __init__(self) -> None:
        self.id = secrets.token_urlsafe(18)
        self.q: asyncio.Queue[str] = asyncio.Queue(maxsize=200)
        self.closed = False
        self.seen = time.monotonic()

    async def send_str(self, data: str) -> None:
        if self.closed:
            return
        if self.q.full():  # drop oldest; state is re-sent every 2 s anyway
            try:
                self.q.get_nowait()
            except asyncio.QueueEmpty:
                pass
        self.q.put_nowait(data)

    async def close(self, code: int = 1000, message: bytes = b"") -> None:
        self.closed = True


class Controller:
    """Owns the asyncio loop thread. Every public method is safe to call from the GUI thread."""

    def __init__(self, directory: Path | None = None, plat: Platform | None = None,
                 bind_ip: str | None = None) -> None:
        self.dir = directory or app_dir()
        self._bind_override = bind_ip  # tests only; the app never passes this
        self.store = ConfigStore(self.dir)
        cfg = self.store.snapshot()
        self.audit = Audit(self.dir)
        self.devices = DeviceStore(self.dir, cfg["server"]["device_idle_expiry_days"])
        self.pairing = Pairing(self.devices, cfg["server"]["require_pc_approval"])
        self.tls = TLS(self.dir)
        self.tls.ensure_ca()
        self.plat = plat or get_platform()
        self.state = LiveState()
        self.loop = asyncio.new_event_loop()
        self.requests: "queue.Queue[dict[str, Any]]" = queue.Queue()
        self.notices: "queue.Queue[str]" = queue.Queue()  # PC notifications (Pomodoro), shown by the GUI
        self.pomo = Pomodoro(lambda: self.store.snapshot()["pomodoro"])
        self._answers: dict[str, asyncio.Future[bool]] = {}
        self.paused = False
        self.running = False
        self.reason = "Starting"
        self.ip: str | None = None
        self.subnet: ipaddress.IPv4Network | None = None
        self.port = cfg["server"]["port"]
        self._runner: web.AppRunner | None = None
        self._sockets: dict[web.WebSocketResponse, dict[str, Any]] = {}
        self._discovered: dict[str, dict[str, str]] = {}
        self._dirty = False
        self._static: dict[str, bytes] = {}
        self._bg: set[asyncio.Task[Any]] = set()
        self.telemetry = Telemetry(self.store, self.plat, self.state, self.mark_changed)
        self.executor = Executor(self.store, self.plat, self.audit, self.state, self._confirm, self.mark_changed)
        self.meetings = Meetings(self.store, self.plat, self.dir, self.mark_changed, VERSION)
        self.executor.meetings = self.meetings
        self.executor.context = lambda: {"net": dict(self.telemetry.net), "lan_ip": self.ip}
        self.icons = IconCache(self.dir, self.plat)
        self.update_info: dict[str, str] | None = None  # set by the GUI's update checker
        self._thread = threading.Thread(target=self._thread_main, name="loadout-server", daemon=True)

    # ================================================================== lifecycle (GUI thread)
    def start(self) -> None:
        self._thread.start()

    def _thread_main(self) -> None:
        asyncio.set_event_loop(self.loop)
        self.loop.create_task(self._main())
        self.loop.run_forever()

    def call(self, coro: Any, timeout: float = 10) -> Any:
        return asyncio.run_coroutine_threadsafe(coro, self.loop).result(timeout)

    def shutdown(self) -> None:
        try:
            self.call(self._stop_site("Quit"), timeout=5)
            self.call(self.telemetry.stop(), timeout=5)
            self.call(self.meetings.stop(), timeout=5)
        except Exception:  # noqa: BLE001
            pass
        self.loop.call_soon_threadsafe(self.loop.stop)

    def set_paused(self, paused: bool) -> None:
        self.paused = paused
        self.audit.event("paused" if paused else "resumed")
        self.loop.call_soon_threadsafe(self.mark_changed)

    def stop_server(self) -> None:
        self.call(self._stop_site("Stopped from the PC"))

    def start_server(self) -> None:
        self.call(self._start_site(force=True))

    def revoke(self, did: str) -> None:
        self.devices.revoke(did)
        self.audit.event("device_revoked", device=did)
        self.loop.call_soon_threadsafe(self._spawn, self._kick(did))

    def revoke_all(self) -> None:
        for d in self.devices.public_list():
            self.revoke(d["id"])
        self.devices.revoke_all()

    def answer(self, rid: str, ok: bool) -> None:
        def _set() -> None:
            fut = self._answers.pop(rid, None)
            if fut and not fut.done():
                fut.set_result(ok)
        self.loop.call_soon_threadsafe(_set)

    def enable_pairing(self) -> None:
        self.pairing.enabled = True
        self.pairing.global_fail.events.clear()
        self.pairing.rotate()

    def trust_current_network(self) -> None:
        ip = self.ip or self._lan_ip()
        if ip:
            self.store.set_trusted_network(subnet_of(ip), self.telemetry.net.get("ssid"))
            self.audit.event("trusted_network_added", subnet=subnet_of(ip), ssid=self.telemetry.net.get("ssid"))
            self.loop.call_soon_threadsafe(self._spawn, self._start_site(force=True))

    def reload_config(self) -> str | None:
        err = self.store.reload()
        self.pairing.require_approval = self.store.snapshot()["server"]["require_pc_approval"]
        self.loop.call_soon_threadsafe(self._spawn, self._push_layout())
        self.loop.call_soon_threadsafe(self._spawn, self._refresh_icons())
        return err

    def status(self) -> dict[str, Any]:
        code, left = self.pairing.current()
        return {
            "running": self.running, "paused": self.paused, "reason": self.reason,
            "url": f"https://{self.ip}:{self.port}/" if self.ip else None,
            "code": code if self.running and self.pairing.enabled else None, "left": left,
            "pairing_enabled": self.pairing.enabled,
            "pending": [{"id": p.id, "name": p.name, "ip": p.ip} for p in self.pairing.waiting()],
            "devices": self.devices.public_list(), "connected": len(self._sockets),
            "fingerprint": self.tls.ca_fingerprint(), "config_error": self.store.error,
            "dir": str(self.dir), "build": f"{BUILD} {DATE}".strip(), "version": VERSION,
        }

    def set_update(self, info: dict[str, str] | None) -> None:
        self.update_info = info
        self.loop.call_soon_threadsafe(self._spawn, self._push_layout())

    # ================================================================== loop side
    def _spawn(self, coro: Any) -> None:
        """create_task + keep a strong reference (asyncio only holds weak refs to tasks)."""
        t = self.loop.create_task(coro)
        self._bg.add(t)
        t.add_done_callback(self._bg.discard)

    async def _main(self) -> None:
        self._load_static()
        await self.telemetry.start()
        await self.meetings.start()
        self._spawn(self._discover_loop())
        self._spawn(self._broadcast_loop())
        self._spawn(self._pomo_loop())
        await self._start_site()
        while True:  # network watcher: rebind when IP changes, stop on untrusted networks
            await asyncio.sleep(10)
            ip = self._lan_ip()
            if ip != self.ip or (self.running != self._trusted(ip)[0]):
                await self._start_site()

    def _lan_ip(self) -> str | None:
        if self._bind_override:
            return self._bind_override
        tn = self.store.snapshot()["server"]["trusted_networks"]["subnets"]
        return choose_lan_ip(self.ip, tn)

    def _load_static(self) -> None:
        d = web_dir()
        for route, (fn, _) in STATIC.items():
            p = d / fn
            if p.exists():
                self._static[route] = p.read_bytes()

    def _trusted(self, ip: str | None) -> tuple[bool, str]:
        if not ip:
            return False, "No private LAN address (connect to your home Wi-Fi)"
        cfg = self.store.snapshot()["server"]["trusted_networks"]
        if not cfg["enabled"]:
            return True, ""
        if not cfg["subnets"]:
            # First run: never auto-trust (it might be a hotel or client network). The user must click
            # "Trust this network" in the PC window.
            return False, "New network: click “Trust this network” to start"
        addr = ipaddress.ip_address(ip)
        if not any(addr in ipaddress.ip_network(s) for s in cfg["subnets"]):
            return False, "Untrusted network: server is off"
        ssid = self.telemetry.net.get("ssid")
        if cfg["ssids"] and ssid and ssid not in ("Wi-Fi",) and ssid not in cfg["ssids"]:
            return False, f"Untrusted Wi-Fi ({ssid}): server is off"
        return True, ""

    async def _start_site(self, force: bool = False) -> None:
        await self._stop_site("Restarting")
        ip = self._lan_ip()
        self.ip = ip
        ok, why = self._trusted(ip)
        if not ok or ip is None:
            self.reason = why
            self.running = False
            return
        cfg = self.store.snapshot()
        self.port = cfg["server"]["port"]
        self.subnet = ipaddress.ip_network(subnet_of(ip))  # type: ignore[assignment]
        ctx = await asyncio.to_thread(self.tls.server_context, ip)
        app = self.build_app()
        self._runner = web.AppRunner(app, access_log=None, handle_signals=False)
        await self._runner.setup()
        site = web.TCPSite(self._runner, host=ip, port=self.port, ssl_context=ctx, shutdown_timeout=1)
        try:
            await site.start()
        except OSError as e:
            self.reason = f"Port {self.port} unavailable ({e.strerror})"
            self.running = False
            await self._runner.cleanup()
            self._runner = None
            return
        self.running, self.reason = True, ""
        self.audit.event("server_started", ip=ip, port=self.port)

    async def _stop_site(self, why: str) -> None:
        for ws in list(self._sockets):
            await ws.close(code=1001, message=b"server stopping")
        self._sockets.clear()
        if self._runner:
            await self._runner.cleanup()
            self._runner = None
            self.audit.event("server_stopped", reason=why)
        self.running, self.reason = False, why

    async def _discover_loop(self) -> None:
        while True:
            try:
                apps = await asyncio.to_thread(self.plat.discover_apps)
                self._discovered = {"d_" + hashlib.sha256(a["path"].encode()).hexdigest()[:12]: a for a in apps}
            except Exception:  # noqa: BLE001
                pass
            await self._refresh_icons()
            await asyncio.sleep(600)

    async def _refresh_icons(self) -> None:
        try:
            if await self.icons.refresh(self.store.snapshot()["actions"]):
                await self._push_layout()
        except Exception:  # noqa: BLE001 - cosmetic
            pass

    async def _pomo_loop(self) -> None:
        while True:
            await asyncio.sleep(0.5)
            try:
                ev = self.pomo.tick()
            except Exception:  # noqa: BLE001 - a timer bug must never take the server down
                continue
            if ev:
                self.notices.put(Pomodoro.notice(ev))
                await self._send_all({"t": "pomo_done", **ev})
                self.mark_changed()

    def mark_changed(self) -> None:
        self._dirty = True

    async def _broadcast_loop(self) -> None:
        last = 0.0
        while True:
            await asyncio.sleep(0.15)
            now = time.monotonic()
            for c in [c for c in self._sockets if isinstance(c, PollClient) and now - c.seen > 45]:
                c.closed = True
                self._sockets.pop(c, None)
            if self._dirty or time.monotonic() - last > 2:
                self._dirty = False
                last = time.monotonic()
                await self._send_all(self._state_msg())

    def _state_msg(self) -> dict[str, Any]:
        snap = self.telemetry.snapshot()
        tog = dict(self.state.toggles)
        mtg = self.meetings.state()
        if mtg is not None:  # in a meeting, the Mic key shows the meeting's own mute state
            for aid, a in self.store.snapshot()["actions"].items():
                if a["type"] == "toggle" and a["kind"] == "mic":
                    tog[aid] = mtg["muted"]
        return {"t": "state", **snap, "running": sorted(self.state.running), "tog": tog,
                "mac": dict(self.state.macros), "paused": self.paused, "pomo": self.pomo.snapshot(), "mtg": mtg}

    def _library(self, cfg: dict[str, Any]) -> dict[str, Any]:
        lib: dict[str, Any] = {}
        for aid, a in cfg["actions"].items():  # names/icons/colours only: never paths or argv
            e: dict[str, Any] = {"n": a["name"], "i": a["icon"], "c": a["color"], "t": _kind(a["type"]),
                                 "confirm": bool(a.get("confirm") or a["type"] == "shell")}
            img = self.icons.key_for(a)
            if img:
                e["img"] = img
            if a["type"] == "evidence":
                e["ev"] = True  # phone asks for an optional note before capturing
            if a["type"] == "toggle" and a["kind"] == "mic":
                e["mic"] = True
            if a["type"] == "toggle":
                e["on"], e["off"] = a["on_label"], a["off_label"]
            if a["type"] == "macro":
                e["steps"] = [(f"Wait {s['wait'] / 1000:g}s" if "wait" in s else
                               cfg["actions"][s["do"]]["name"] if "do" in s else
                               f"Close {cfg['actions'][s['close']]['name']}" if "close" in s else
                               f"{cfg['actions'][s['set']]['name']} {'on' if s['value'] else 'off'}")
                              for s in a["steps"]]
            lib[aid] = e
        return lib

    def _hello(self, dev: dict[str, Any]) -> dict[str, Any]:
        cfg = self.store.snapshot()
        disc = []
        if cfg["server"]["allow_phone_add_discovered_apps"]:
            disc = [{"id": k, "n": v["name"][:24]} for k, v in self._discovered.items() if k not in cfg["actions"]]
        return {"t": "hello", "device": {"id": dev["id"], "name": dev["name"]}, "lib": self._library(cfg),
                "disc": disc[:400], "pages": cfg["pages"], "look": cfg["look"], "paused": self.paused,
                "build": f"{BUILD} {DATE}".strip(), "upd": self.update_info}

    async def _push_layout(self) -> None:
        for ws, meta in list(self._sockets.items()):
            await self._send(ws, self._hello(meta["dev"]))

    async def _send(self, ws: web.WebSocketResponse, msg: dict[str, Any]) -> None:
        if not ws.closed:
            try:
                await ws.send_str(json.dumps(msg, separators=(",", ":")))
            except (ConnectionError, RuntimeError):
                pass

    async def _send_all(self, msg: dict[str, Any]) -> None:
        live = {d["id"] for d in self.devices.public_list()}
        for ws, meta in list(self._sockets.items()):
            if meta["dev"]["id"] not in live:
                self._sockets.pop(ws, None)
                await ws.close(code=4001, message=b"revoked")
                continue
            await self._send(ws, msg)

    async def _kick(self, did: str) -> None:
        for ws, meta in list(self._sockets.items()):
            if meta["dev"]["id"] == did:
                await self._send(ws, {"t": "revoked"})
                await ws.close(code=4001, message=b"revoked")
                self._sockets.pop(ws, None)

    async def _confirm(self, device: str, action: str) -> bool:
        rid = secrets.token_hex(8)
        fut: asyncio.Future[bool] = self.loop.create_future()
        self._answers[rid] = fut
        self.requests.put({"kind": "confirm", "id": rid, "text": f"{device} wants to run “{action}”."})
        try:
            return await asyncio.wait_for(fut, timeout=30)
        except asyncio.TimeoutError:
            return False
        finally:
            self._answers.pop(rid, None)

    # ================================================================== HTTP app
    def build_app(self) -> web.Application:
        app = web.Application(middlewares=[self._mw_guard], client_max_size=16 * 1024)
        app.router.add_get("/ws", self.h_ws)
        app.router.add_get("/ca.crt", self.h_ca)
        app.router.add_get("/api/session", self.h_session)
        app.router.add_post("/api/pair", self.h_pair)
        app.router.add_get("/api/pair/{pid}", self.h_pair_poll)
        app.router.add_post("/api/logout", self.h_logout)
        app.router.add_post("/api/poll/start", self.h_poll_start)
        app.router.add_get("/api/poll/{cid}", self.h_poll)
        app.router.add_post("/api/msg/{cid}", self.h_msg)
        app.router.add_get(r"/icon/{key:[0-9a-f]{16}}.png", self.h_icon)
        app.router.add_get(r"/art/{key:[0-9a-f]{16}}", self.h_art)
        for route in STATIC:
            app.router.add_get(route, self.h_static)
        return app

    @web.middleware
    async def _mw_guard(self, request: web.Request, handler: Any) -> web.StreamResponse:
        if self.ip is None or request.host not in allowed_hosts(self.ip, self.port):
            resp: web.StreamResponse = web.Response(status=421, text="Misdirected request")
        elif not self._remote_ok(request):
            resp = web.Response(status=403, text="Forbidden")
        else:
            try:
                resp = await handler(request)
            except web.HTTPException as e:
                resp = web.Response(status=e.status, text=e.reason or "Error")
        if not resp.prepared:
            for k, v in SEC_HEADERS.items():
                resp.headers.setdefault(k, v)
        return resp

    def _remote_ok(self, request: web.Request) -> bool:
        try:
            return self.subnet is not None and ipaddress.ip_address(request.remote or "") in self.subnet
        except ValueError:
            return False

    def _origin_ok(self, request: web.Request) -> bool:
        return self.ip is not None and request.headers.get("Origin") in allowed_origins(self.ip, self.port)

    def _xhr_ok(self, request: web.Request) -> bool:
        return request.headers.get("X-Loadout") == "1"

    def _device(self, request: web.Request) -> dict[str, Any] | None:
        return self.devices.lookup(request.cookies.get(COOKIE))

    async def h_static(self, request: web.Request) -> web.Response:
        body = self._static.get(request.path)
        if body is None:
            raise web.HTTPNotFound()
        _, ctype = STATIC[request.path]
        resp = web.Response(body=body, headers={"Content-Type": ctype})
        if request.path not in ("/",):
            resp.headers["Cache-Control"] = "no-cache"
        return resp

    async def h_icon(self, request: web.Request) -> web.Response:
        if not self._device(request):  # paired phones only (cookie is SameSite=Strict)
            raise web.HTTPUnauthorized()
        f = self.icons.file(request.match_info["key"])
        if f is None:
            raise web.HTTPNotFound()
        body = await asyncio.to_thread(f.read_bytes)
        return web.Response(body=body, headers={"Content-Type": "image/png", "Cache-Control": "private, max-age=86400"})

    async def h_art(self, request: web.Request) -> web.Response:
        if not self._device(request):
            raise web.HTTPUnauthorized()
        hit = self.telemetry.art.get(request.match_info["key"])
        if hit is None:
            raise web.HTTPNotFound()
        body, ctype = hit
        return web.Response(body=body, headers={"Content-Type": ctype, "Cache-Control": "private, max-age=3600"})

    async def h_ca(self, request: web.Request) -> web.Response:
        return web.Response(body=self.tls.ca_der(), headers={
            "Content-Type": "application/x-x509-ca-cert",
            "Content-Disposition": 'attachment; filename="loadout-ca.crt"'})

    async def h_session(self, request: web.Request) -> web.Response:
        if not self._xhr_ok(request):
            raise web.HTTPForbidden()
        dev = self._device(request)
        return web.json_response({"paired": bool(dev), "name": dev["name"] if dev else None,
                                  "fp": self.tls.ca_fingerprint()})

    async def h_pair(self, request: web.Request) -> web.Response:
        if not (self._xhr_ok(request) and self._origin_ok(request)):
            raise web.HTTPForbidden()
        if request.content_type != "application/json":
            raise web.HTTPUnsupportedMediaType()
        try:
            body = await request.json()
            code = str(body.get("code", ""))[:6]
            name = NAME_RE.sub("", str(body.get("name", "Phone")))[:32].strip() or "Phone"
        except (ValueError, AttributeError):
            raise web.HTTPBadRequest()
        ip = request.remote or "?"
        ua = request.headers.get("User-Agent", "")[:200]
        res = self.pairing.attempt(code, name, ip, ua)
        self.audit.event("pair_attempt", ip=ip, ok="pending" in res, name=name)
        if "pending" in res:
            if self.pairing.require_approval:
                self.requests.put({"kind": "pair", "id": res["pending"], "text": f"{name} ({ip}) wants to pair."})
            return web.json_response({"pending": res["pending"]})
        status = 429 if "retry_after" in res else 403
        hdr = {"Retry-After": str(res["retry_after"])} if "retry_after" in res else {}
        return web.json_response(res, status=status, headers=hdr)

    async def h_pair_poll(self, request: web.Request) -> web.Response:
        if not self._xhr_ok(request):
            raise web.HTTPForbidden()
        pid = request.match_info["pid"][:64]
        res = self.pairing.poll(pid, request.remote or "?")
        if res["state"] == "approved":
            resp = web.json_response({"state": "approved"})
            resp.set_cookie(COOKIE, res["token"], max_age=365 * 86400, secure=True, httponly=True,
                            samesite="Strict", path="/")
            self.audit.event("device_paired", ip=request.remote)
            return resp
        return web.json_response({"state": res["state"]})

    async def h_logout(self, request: web.Request) -> web.Response:
        if not (self._xhr_ok(request) and self._origin_ok(request)):
            raise web.HTTPForbidden()
        dev = self._device(request)
        if dev:
            self.revoke(dev["id"])
        resp = web.json_response({"ok": True})
        resp.del_cookie(COOKIE, path="/", secure=True, httponly=True, samesite="Strict")
        return resp

    async def h_ws(self, request: web.Request) -> web.StreamResponse:
        if not self._origin_ok(request):  # Cross-Site WebSocket Hijacking defence
            self.audit.event("ws_bad_origin", ip=request.remote, origin=request.headers.get("Origin"))
            raise web.HTTPForbidden()
        dev = self._device(request)
        if not dev:
            raise web.HTTPUnauthorized()
        if sum(1 for m in self._sockets.values() if m["dev"]["id"] == dev["id"]) >= MAX_SOCKETS_PER_DEVICE:
            raise web.HTTPTooManyRequests()
        ws = web.WebSocketResponse(heartbeat=20, max_msg_size=MAX_WS_MSG, compress=False)
        await ws.prepare(request)
        ip = request.remote or "?"
        self._sockets[ws] = {"dev": dev, "ip": ip, "all": TokenBucket(10, 20), "press": TokenBucket(4, 8)}
        self.devices.touch(dev["id"], ip)
        self.audit.event("ws_connect", device=dev["name"], ip=ip)
        await self._send(ws, self._hello(dev))
        await self._send(ws, self._state_msg())
        try:
            async for msg in ws:
                if msg.type != WSMsgType.TEXT:
                    break
                meta = self._sockets.get(ws)
                if meta is None or self.devices.lookup(request.cookies.get(COOKIE)) is None:
                    break  # revoked or expired mid-session
                if not meta["all"].take():
                    await self._send(ws, {"t": "err", "m": "Slow down"})
                    continue
                try:
                    data = json.loads(msg.data)
                    if not isinstance(data, dict):
                        raise ValueError
                except (ValueError, RecursionError):
                    await self._send(ws, {"t": "err", "m": "Bad message"})
                    continue
                await self._on_msg(ws, meta, data)
        finally:
            self._sockets.pop(ws, None)
            self.audit.event("ws_disconnect", device=dev["name"])
        return ws

    # ------------------------------------------------------------ HTTP fallback transport
    def _poll_auth(self, request: web.Request, need_origin: bool) -> dict[str, Any]:
        if not self._xhr_ok(request) or (need_origin and not self._origin_ok(request)):
            raise web.HTTPForbidden()
        dev = self._device(request)
        if not dev:
            raise web.HTTPUnauthorized()
        return dev

    def _poll_client(self, request: web.Request, dev: dict[str, Any]) -> tuple[PollClient, dict[str, Any]]:
        cid = request.match_info["cid"][:40]
        for c, meta in self._sockets.items():
            if isinstance(c, PollClient) and hmac.compare_digest(c.id, cid) and meta["dev"]["id"] == dev["id"]:
                return c, meta
        raise web.HTTPGone()  # expired: the phone starts a new session

    async def h_poll_start(self, request: web.Request) -> web.Response:
        dev = self._poll_auth(request, need_origin=True)
        if sum(1 for m in self._sockets.values() if m["dev"]["id"] == dev["id"]) >= MAX_SOCKETS_PER_DEVICE:
            # replace this device's oldest poll session instead of refusing (phones reload often)
            olds = [c for c, m in self._sockets.items() if isinstance(c, PollClient) and m["dev"]["id"] == dev["id"]]
            if not olds:
                raise web.HTTPTooManyRequests()
            oldest = min(olds, key=lambda c: c.seen)
            oldest.closed = True
            self._sockets.pop(oldest, None)
        pc = PollClient()
        ip = request.remote or "?"
        self._sockets[pc] = {"dev": dev, "ip": ip, "all": TokenBucket(10, 20), "press": TokenBucket(4, 8)}  # type: ignore[index]
        self.devices.touch(dev["id"], ip)
        self.audit.event("poll_connect", device=dev["name"], ip=ip)
        await self._send(pc, self._hello(dev))  # type: ignore[arg-type]
        await self._send(pc, self._state_msg())  # type: ignore[arg-type]
        return web.json_response({"cid": pc.id})

    async def h_poll(self, request: web.Request) -> web.Response:
        dev = self._poll_auth(request, need_origin=False)
        pc, _ = self._poll_client(request, dev)
        pc.seen = time.monotonic()
        msgs: list[Any] = []
        try:
            first = await asyncio.wait_for(pc.q.get(), timeout=15)
            msgs.append(json.loads(first))
            while not pc.q.empty() and len(msgs) < 50:
                msgs.append(json.loads(pc.q.get_nowait()))
        except asyncio.TimeoutError:
            pass
        if pc.closed:
            return web.json_response({"msgs": msgs, "closed": True})
        return web.json_response({"msgs": msgs})

    async def h_msg(self, request: web.Request) -> web.Response:
        dev = self._poll_auth(request, need_origin=True)
        pc, meta = self._poll_client(request, dev)
        if request.content_type != "application/json":
            raise web.HTTPUnsupportedMediaType()
        pc.seen = time.monotonic()
        if not meta["all"].take():
            await self._send(pc, {"t": "err", "m": "Slow down"})  # type: ignore[arg-type]
            return web.json_response({"ok": False})
        try:
            data = json.loads(await request.text())
            if not isinstance(data, dict):
                raise ValueError
        except (ValueError, RecursionError):
            await self._send(pc, {"t": "err", "m": "Bad message"})  # type: ignore[arg-type]
            return web.json_response({"ok": False})
        await self._on_msg(pc, meta, data)  # type: ignore[arg-type]
        return web.json_response({"ok": True})

    async def _on_msg(self, ws: web.WebSocketResponse, meta: dict[str, Any], d: dict[str, Any]) -> None:
        t = d.get("t")
        dev = meta["dev"]
        if t == "ping":
            await self._send(ws, {"t": "pong"})
        elif t == "press":
            aid = d.get("id")
            if not isinstance(aid, str) or len(aid) > 48:
                return
            if self.paused:
                await self._send(ws, {"t": "toast", "m": "Paused on the PC", "warn": True})
                return
            if not meta["press"].take():
                await self._send(ws, {"t": "toast", "m": "Too many presses", "warn": True})
                return
            note = d.get("note") if isinstance(d.get("note"), str) else ""
            self._spawn(self._press(ws, aid, dev["name"], note[:4000]))
        elif t == "media":
            cmd = d.get("cmd")
            if cmd not in ("toggle", "next", "prev", "mute", "volume_up", "volume_down") or self.paused:
                return
            src = d.get("src") if isinstance(d.get("src"), str) and len(d["src"]) <= 24 else None
            try:
                await self.plat.media(cmd, src)
                self.audit.event("media", device=dev["name"], cmd=cmd)
            except PermissionError as e:  # fixed text from the platform layer (e.g. Accessibility missing)
                self.audit.event("media_failed", device=dev["name"], cmd=cmd, err="permission")
                await self._send(ws, {"t": "toast", "m": str(e)[:160], "warn": True})
            except Exception as e:  # noqa: BLE001
                self.audit.event("media_failed", device=dev["name"], cmd=cmd, err=type(e).__name__)
                await self._send(ws, {"t": "toast", "m": "Media control failed on the PC", "warn": True})
        elif t == "layout":
            try:
                res = self.store.update_layout(d.get("pages"), d.get("look"))
            except ConfigError as e:
                await self._send(ws, {"t": "toast", "m": f"Not saved: {e}"[:120], "warn": True})
                await self._send(ws, self._hello(dev))
                return
            self.audit.event("layout_changed", device=dev["name"])
            for other in list(self._sockets):
                await self._send(other, {"t": "layout", **res})
        elif t == "add_app":
            did = d.get("id")
            cfg = self.store.snapshot()
            if not cfg["server"]["allow_phone_add_discovered_apps"] or not isinstance(did, str):
                return
            app = self._discovered.get(did)
            if not app:
                await self._send(ws, {"t": "toast", "m": "App not found on PC", "warn": True})
                return
            try:
                self.store.add_discovered_app(did, app["name"], app["path"], app.get("process") or None)
            except ConfigError as e:
                await self._send(ws, {"t": "toast", "m": str(e)[:120], "warn": True})
                return
            self.audit.event("app_added", device=dev["name"], app=app["name"])
            await self._push_layout()
            self._spawn(self._refresh_icons())
        elif t == "pomo":
            cmd = d.get("cmd")
            if cmd == "set":
                try:
                    self.store.update_pomodoro(d.get("cfg"))
                except ConfigError as e:
                    await self._send(ws, {"t": "toast", "m": f"Not saved: {e}"[:120], "warn": True})
                    return
                self.pomo.settings_changed()
            elif cmd in ("start", "pause", "skip", "reset", "more"):
                getattr(self.pomo, cmd)()
            else:
                return
            self.mark_changed()
        elif t == "devices":
            await self._send(ws, {"t": "devices", "list": [
                {"name": x["name"], "seen": x["seen"], "me": x["id"] == dev["id"]} for x in self.devices.public_list()]})

    async def _press(self, ws: web.WebSocketResponse, aid: str, device: str, note: str = "") -> None:
        try:
            m = await self.executor.press(aid, device, note)
            await self._send(ws, {"t": "toast", "m": m})
        except ActionError as e:
            await self._send(ws, {"t": "toast", "m": str(e)[:120], "warn": True})
        self.mark_changed()
