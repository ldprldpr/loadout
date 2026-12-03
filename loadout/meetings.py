"""Meeting mute state for the Mic key: Microsoft Teams (local third-party API) and Zoom (macOS menu).

Teams: the new Teams client exposes a WebSocket on 127.0.0.1:8124 when the user turns on
  Settings -> Privacy -> Manage API -> "Enable API". The first toggle from Loadout during a meeting makes
  Teams show an Allow/Block prompt; on Allow it sends a pairing token, kept 0600 in the app folder.
  Loopback only, plain ws:// (that is what Teams serves); messages are size-capped and treated as data.
Zoom: macOS only, read/click the "Mute audio"/"Unmute audio" item in Zoom's Meeting menu through
  System Events (needs the Accessibility permission Loadout already uses for hotkeys).
"""
from __future__ import annotations

import asyncio
import json
import re
import time
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlencode

import aiohttp

from .config import ConfigStore, atomic_write
from .platforms.base import Platform

TEAMS_URL = "ws://127.0.0.1:8124"
TEAMS_PROCS = {"ms-teams.exe", "msteams", "teams.exe", "microsoft teams", "ms-teams"}
ZOOM_PROCS = {"zoom.us"}
TOKEN_RE = re.compile(r"^[A-Za-z0-9._~+/=-]{8,512}$")
MAX_MSG = 64 * 1024


class Meetings:
    def __init__(self, store: ConfigStore, plat: Platform, directory: Path, changed: Callable[[], None],
                 version: str = "1") -> None:
        self.store, self.plat, self.changed = store, plat, changed
        self.token_path = directory / "teams-token"
        self.version = version
        self.teams: dict[str, Any] = {"connected": False, "in": False, "muted": False, "can": False}
        self.zoom: str | None = None  # "muted" | "live" | None
        self._ws: aiohttp.ClientWebSocketResponse | None = None
        self._req = 0
        self._procs: set[str] = set()
        self._procs_at = 0.0
        self._tasks: list[asyncio.Task[None]] = []
        self._http: aiohttp.ClientSession | None = None

    # ------------------------------------------------------------------ public
    def state(self) -> dict[str, Any] | None:
        if self.teams["connected"] and self.teams["in"]:
            return {"app": "Teams", "muted": bool(self.teams["muted"])}
        if self.zoom in ("muted", "live"):
            return {"app": "Zoom", "muted": self.zoom == "muted"}
        return None

    async def set_muted(self, value: bool) -> str:
        st = self.state()
        if st is None:
            raise RuntimeError("no meeting")
        if st["muted"] == value:
            return st["app"]
        if st["app"] == "Teams":
            await self._teams_send("toggle-mute")
            self.teams["muted"] = value  # optimistic; Teams confirms with a meetingUpdate
        else:
            ok = await asyncio.to_thread(self.plat.zoom_set_muted, value)
            if not ok:
                raise RuntimeError("Zoom menu item not found")
            self.zoom = "muted" if value else "live"
        self.changed()
        return st["app"]

    def teams_needs_pairing(self) -> bool:
        return bool(self.teams["connected"]) and not self._token()

    async def request_teams_pairing(self) -> None:
        """Any action from an unpaired app makes Teams show its Allow/Block prompt (during a meeting)."""
        await self._teams_send("toggle-mute")

    async def start(self) -> None:
        self._http = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=None, connect=3))
        self._tasks = [asyncio.create_task(self._teams_loop()), asyncio.create_task(self._zoom_loop())]

    async def stop(self) -> None:
        for t in self._tasks:
            t.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        if self._http:
            await self._http.close()

    # ------------------------------------------------------------------ helpers
    async def _running(self) -> set[str]:
        if time.monotonic() - self._procs_at > 8:
            try:
                self._procs = await asyncio.to_thread(self.plat.running_names)
            except Exception:  # noqa: BLE001
                self._procs = set()
            self._procs_at = time.monotonic()
        return self._procs

    def _cfg(self) -> dict[str, bool]:
        return self.store.snapshot()["integrations"].get("meetings", {"teams": True, "zoom": True})

    def _token(self) -> str:
        try:
            t = self.token_path.read_text(encoding="utf-8").strip()
            return t if TOKEN_RE.match(t) else ""
        except OSError:
            return ""

    # ------------------------------------------------------------------ Teams
    async def _teams_send(self, action: str) -> None:
        if self._ws is None or self._ws.closed:
            raise RuntimeError("Teams API not connected")
        self._req += 1
        await self._ws.send_str(json.dumps({"action": action, "parameters": {}, "requestId": self._req}))

    def teams_message(self, raw: str) -> bool:
        """Apply one message from Teams. Returns True when the visible state changed."""
        if len(raw) > MAX_MSG:
            return False
        try:
            d = json.loads(raw)
        except (ValueError, RecursionError):
            return False
        if not isinstance(d, dict):
            return False
        tok = d.get("tokenRefresh")
        if isinstance(tok, str) and TOKEN_RE.match(tok):
            atomic_write(self.token_path, tok)
        mu = d.get("meetingUpdate")
        if not isinstance(mu, dict):
            return False
        ms = mu.get("meetingState") if isinstance(mu.get("meetingState"), dict) else {}
        perms = mu.get("meetingPermissions") if isinstance(mu.get("meetingPermissions"), dict) else {}
        before = dict(self.teams)
        self.teams.update({"in": bool(ms.get("isInMeeting")), "muted": bool(ms.get("isMuted")),
                           "can": bool(perms.get("canToggleMute", True))})
        return before != self.teams

    async def _teams_loop(self) -> None:
        while True:
            if not self._cfg().get("teams") or not (await self._running()) & TEAMS_PROCS or self._http is None:
                if self.teams["connected"]:
                    self.teams.update(connected=False, **{"in": False})
                    self.changed()
                await asyncio.sleep(10)
                continue
            q = urlencode({"token": self._token(), "protocol-version": "2.0.0", "manufacturer": "Loadout",
                           "device": "Loadout", "app": "Loadout", "app-version": self.version})
            try:
                async with self._http.ws_connect(f"{TEAMS_URL}?{q}", max_msg_size=MAX_MSG, autoping=True,
                                                 heartbeat=30) as ws:
                    self._ws = ws
                    self.teams["connected"] = True
                    async for msg in ws:
                        if msg.type != aiohttp.WSMsgType.TEXT:
                            break
                        if self.teams_message(msg.data):
                            self.changed()
            except (aiohttp.ClientError, asyncio.TimeoutError, OSError):
                pass
            finally:
                self._ws = None
                if self.teams["connected"] or self.teams["in"]:
                    self.teams.update(connected=False, **{"in": False})
                    self.changed()
            await asyncio.sleep(10)

    # ------------------------------------------------------------------ Zoom (macOS)
    async def _zoom_loop(self) -> None:
        while True:
            st = None
            if self._cfg().get("zoom") and self.plat.name == "macos" and (await self._running()) & ZOOM_PROCS:
                try:
                    st = await asyncio.to_thread(self.plat.zoom_state)
                except Exception:  # noqa: BLE001
                    st = None
            if st != self.zoom:
                self.zoom = st
                self.changed()
            await asyncio.sleep(3 if st else 8)
