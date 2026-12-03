"""Executes PC-configured actions by ID. The phone never supplies commands, paths or arguments."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from . import evidence
from .audit import Audit
from .config import ConfigStore
from .platforms.base import Platform, run

ConfirmFn = Callable[[str, str], Awaitable[bool]]


@dataclass
class LiveState:
    toggles: dict[str, bool] = field(default_factory=dict)
    macros: dict[str, dict[str, Any]] = field(default_factory=dict)
    running: set[str] = field(default_factory=set)


class ActionError(Exception):
    """User-facing error text (safe to send to the phone)."""


class Executor:
    def __init__(self, store: ConfigStore, plat: Platform, audit: Audit, state: LiveState,
                 confirm: ConfirmFn, changed: Callable[[], None]) -> None:
        self.store, self.plat, self.audit, self.state = store, plat, audit, state
        self.confirm, self.changed = confirm, changed
        self._sem = asyncio.Semaphore(4)
        self.meetings: Any = None  # set by the Controller (Teams/Zoom mute state)
        self.context: Callable[[], dict[str, Any]] = dict  # evidence context (network, LAN IP)

    async def press(self, aid: str, device: str, note: str = "") -> str:
        cfg = self.store.snapshot()
        a = cfg["actions"].get(aid)
        if a is None:
            raise ActionError("Unknown key")
        if a.get("confirm") or a["type"] == "shell":
            if a["type"] == "shell" and not cfg["server"]["allow_shell_actions"]:
                self.audit.event("press_refused", device=device, action=aid, reason="shell disabled")
                raise ActionError("Shell actions are turned off on the PC")
            ok = await self.confirm(device, a["name"])
            if not ok:
                self.audit.event("press_denied", device=device, action=aid)
                raise ActionError("Not approved on the PC")
        async with self._sem:
            try:
                msg = await self._run(aid, a, cfg, device, note)
            except ActionError:
                raise
            except PermissionError as e:  # platform-provided fix-it text (no paths or secrets)
                self.audit.event("press_failed", device=device, action=aid, err="permission")
                raise ActionError(str(e)[:160]) from e
            except Exception as e:  # noqa: BLE001 - never leak tracebacks to the phone
                self.audit.event("press_failed", device=device, action=aid, err=type(e).__name__)
                raise ActionError(f"{a['name']} failed on the PC") from e
        self.audit.event("press", device=device, action=aid, type=a["type"])
        return msg

    async def _run(self, aid: str, a: dict[str, Any], cfg: dict[str, Any], device: str, note: str = "") -> str:
        t = a["type"]
        p = self.plat
        if t == "app":
            await asyncio.to_thread(p.launch_app, a)
            self.state.running.add(aid)
            return f"{a['name']} opened"
        if t == "url":
            await asyncio.to_thread(p.open_url, a["url"])
            return f"{a['name']} opened"
        if t == "hotkey":
            await asyncio.to_thread(p.hotkey, a["keys"])
            return f"{a['name']} sent"
        if t == "media":
            await p.media({"play_pause": "toggle", "previous": "prev"}.get(a["cmd"], a["cmd"]))
            return a["name"]
        if t == "lock":
            await asyncio.to_thread(p.lock)
            return "PC locked"
        if t == "screenshot":
            await asyncio.to_thread(p.screenshot, a["dir"])
            return "Screenshot saved on PC"
        if t == "evidence":
            png, _ = await asyncio.to_thread(evidence.capture, p, a["dir"], evidence.clean_note(note),
                                             self.context(), device)
            self.audit.event("evidence", device=device, file=png)
            return "Evidence saved · " + png.replace("\\", "/").rsplit("/", 1)[-1]
        if t == "shell":
            cp = await asyncio.to_thread(run, a["argv"], a["timeout"])
            return f"{a['name']} finished (exit {cp.returncode})"
        if t == "toggle":
            m = self.meetings
            if a["kind"] == "mic" and m is not None:
                st = m.state()
                if st is not None:  # in a Teams/Zoom meeting: the key drives the meeting's own mute
                    app = await m.set_muted(not st["muted"])
                    self.state.toggles[aid] = not st["muted"]
                    return f"{app}: {a['on_label'] if not st['muted'] else a['off_label']}"
                if m.teams_needs_pairing():
                    await m.request_teams_pairing()
                    return "Teams: click Allow in Teams (needs an active meeting)"
            new = not self.state.toggles.get(aid, False)
            await self.set_toggle(aid, a, new, cfg)
            return f"{a['name']}: {a['on_label'] if new else a['off_label']}"
        if t == "macro":
            return await self._macro(aid, a, cfg, device)
        raise ActionError("Unsupported action")

    async def set_toggle(self, aid: str, a: dict[str, Any], value: bool, cfg: dict[str, Any]) -> None:
        kind = a["kind"]
        if kind == "mic":
            await asyncio.to_thread(self.plat.set_mic_muted, value)
        elif kind == "vpn":
            argv = cfg["vpn"]["up" if value else "down"]
            if not argv:
                raise ActionError("Set vpn.up / vpn.down in config.json on the PC")
            cp = await asyncio.to_thread(run, argv, 60)
            if cp.returncode != 0:
                raise ActionError(f"VPN command failed (exit {cp.returncode})")
        else:
            cp = await asyncio.to_thread(run, a["on" if value else "off"], 30)
            if cp.returncode != 0:
                raise ActionError(f"{a['name']} command failed (exit {cp.returncode})")
        self.state.toggles[aid] = value
        self.changed()

    async def _macro(self, aid: str, a: dict[str, Any], cfg: dict[str, Any], device: str) -> str:
        cur = self.state.macros.get(aid)
        if cur and not cur.get("done"):
            raise ActionError(f"{a['name']} is already running")
        steps = a["steps"]
        n = len(steps)
        acts = cfg["actions"]
        try:
            for i, st in enumerate(steps, 1):
                if "wait" in st:
                    txt = f"Wait {st['wait'] / 1000:g}s"
                elif "do" in st:
                    txt = acts[st["do"]]["name"]
                elif "close" in st:
                    txt = f"Close {acts[st['close']]['name']}"
                else:
                    txt = f"{acts[st['set']]['name']} {'on' if st['value'] else 'off'}"
                self.state.macros[aid] = {"i": i, "n": n, "txt": txt[:32], "done": False}
                self.changed()
                if "wait" in st:
                    await asyncio.sleep(st["wait"] / 1000)
                elif "do" in st:
                    sub = acts[st["do"]]
                    if sub.get("confirm") or sub["type"] == "shell":
                        if sub["type"] == "shell" and not cfg["server"]["allow_shell_actions"]:
                            raise ActionError("Shell actions are turned off on the PC")
                        if not await self.confirm(device, sub["name"]):
                            raise ActionError("Not approved on the PC")
                    await self._run(st["do"], sub, cfg, device)
                    await asyncio.sleep(0.4)
                elif "close" in st:
                    await asyncio.to_thread(self.plat.close_app, acts[st["close"]])
                    self.state.running.discard(st["close"])
                else:
                    await self.set_toggle(st["set"], acts[st["set"]], st["value"], cfg)
            self.state.macros[aid] = {"i": n, "n": n, "txt": "", "done": True}
            return f"{a['name']} finished"
        except Exception:
            self.state.macros.pop(aid, None)
            raise
        finally:
            self.changed()
            asyncio.get_running_loop().call_later(2.0, self._clear_done, aid)

    def _clear_done(self, aid: str) -> None:
        m = self.state.macros.get(aid)
        if m and m.get("done"):
            self.state.macros.pop(aid, None)
            self.changed()
