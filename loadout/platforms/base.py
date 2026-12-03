"""Platform interface + shared helpers. All subprocesses use argv lists (never shell=True)."""
from __future__ import annotations

import getpass
import ipaddress
import os
import socket
import re
# security: argv-only usage, audited in run()
import subprocess  # nosec B404
import sys
import time
import webbrowser
from pathlib import Path
from typing import Any

import psutil

IS_WIN = sys.platform == "win32"
CREATE_NO_WINDOW = 0x08000000
DETACHED_PROCESS = 0x00000008
CREATE_NEW_PROCESS_GROUP = 0x00000200
MAX_OUT = 256 * 1024


def run(argv: list[str], timeout: float = 10.0, stdin: str | None = None,
        max_out: int = MAX_OUT) -> subprocess.CompletedProcess[str]:
    """Run a helper command, capture output, never through a shell, hidden console on Windows."""
    if not argv or not all(isinstance(a, str) for a in argv):
        raise ValueError("argv must be a non-empty list of strings")
    kw: dict[str, Any] = {}
    if IS_WIN:
        kw["creationflags"] = CREATE_NO_WINDOW
    # security: argv list from config/hardcoded, shell=False
    cp = subprocess.run(  # nosec B603
        argv, input=stdin, capture_output=True, text=True, timeout=timeout, check=False,
        encoding="utf-8", errors="replace", **kw)
    cp.stdout = (cp.stdout or "")[:max_out]
    cp.stderr = (cp.stderr or "")[:MAX_OUT]
    return cp


def spawn(argv: list[str], cwd: str | None = None) -> None:
    """Start a long-running program detached from Loadout (apps the user launches)."""
    kw: dict[str, Any] = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL,
                          "stderr": subprocess.DEVNULL, "close_fds": True, "cwd": cwd}
    if IS_WIN:
        kw["creationflags"] = DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    else:
        kw["start_new_session"] = True
    # security: argv list from PC-side config only
    subprocess.Popen(argv, **kw)  # nosec B603


def expand(path: str) -> str:
    return os.path.expandvars(os.path.expanduser(path))


VPN_PREFIXES = ("utun", "tun", "tap", "wg", "ppp", "ipsec", "nordlynx", "proton")
VPN_WORDS = ("vpn", "wireguard", "openvpn", "wintun", "tap-windows", "viscosity", "fortinet", "forticlient",
             "globalprotect", "pangp", "anyconnect", "cisco")
VPN_IGNORE = ("tailscale",)  # mesh networking; doesn't carry internet traffic by default
# Tunnel addresses that are NOT a VPN: 198.18.0.0/15 is used internally by proxy/filter apps (fake-IP),
# 100.64.0.0/10 by Tailscale-style overlays.
NOT_VPN_NETS = (ipaddress.ip_network("198.18.0.0/15"), ipaddress.ip_network("100.64.0.0/10"))

_PING_RE = re.compile(r"[=<]\s*(\d+(?:[.,]\d+)?)\s*ms", re.I)

_KEYMAP = {
    "ctrl": "ctrl", "control": "ctrl", "shift": "shift", "alt": "alt", "option": "alt", "opt": "alt",
    "cmd": "cmd", "win": "cmd", "super": "cmd", "meta": "cmd", "enter": "enter", "return": "enter",
    "esc": "esc", "escape": "esc", "tab": "tab", "space": "space", "up": "up", "down": "down",
    "left": "left", "right": "right", "home": "home", "end": "end", "pageup": "page_up",
    "pagedown": "page_down", "delete": "delete", "backspace": "backspace",
}


class Platform:
    name = "generic"

    def __init__(self) -> None:
        self._kb = None
        self._me = getpass.getuser()

    # ---- apps -----------------------------------------------------------------
    def discover_apps(self) -> list[dict[str, str]]:
        return []

    def launch_app(self, a: dict[str, Any]) -> None:
        path = expand(a["path"])
        if not os.path.isabs(path) or not os.path.exists(path):
            raise FileNotFoundError("app path not found")
        spawn([path, *a.get("args", [])], cwd=os.path.dirname(path))

    def open_url(self, url: str) -> None:
        if not re.match(r"^https?://", url):
            raise ValueError("only http(s) URLs")
        webbrowser.open(url, new=2)

    def running_names(self) -> set[str]:
        out: set[str] = set()
        for p in psutil.process_iter(["name"]):
            try:
                n = p.info.get("name")
                if n:
                    out.add(n.lower())
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
        return out

    def close_app(self, a: dict[str, Any]) -> int:
        """Politely terminate the user's own processes matching the action's process name."""
        target = (a.get("process") or os.path.basename(a.get("path", ""))).lower()
        if not target:
            return 0
        n = 0
        me = os.getpid()
        for p in psutil.process_iter(["name", "username"]):
            try:
                if p.pid != me and (p.info.get("name") or "").lower() == target and _same_user(p.info.get("username"), self._me):
                    p.terminate()
                    n += 1
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
        return n

    # ---- input ----------------------------------------------------------------
    def _keyboard(self):
        if self._kb is None:
            from pynput.keyboard import Controller  # lazy: needs Accessibility on macOS
            self._kb = Controller()
        return self._kb

    def hotkey(self, keys: str) -> None:
        from pynput.keyboard import Key
        kb = self._keyboard()
        seq = []
        for part in keys.lower().split("+"):
            name = _KEYMAP.get(part, part)
            if re.fullmatch(r"f([1-9]|1[0-9]|2[0-4])", name):
                seq.append(getattr(Key, name))
            elif len(name) == 1:
                seq.append(name)
            elif hasattr(Key, name):
                seq.append(getattr(Key, name))
            else:
                raise ValueError(f"unknown key {part!r}")
        for k in seq:
            kb.press(k)
        for k in reversed(seq):
            kb.release(k)

    def media_key(self, cmd: str) -> None:
        from pynput.keyboard import Key
        m = {"play_pause": Key.media_play_pause, "next": Key.media_next, "previous": Key.media_previous,
             "volume_up": Key.media_volume_up, "volume_down": Key.media_volume_down, "mute": Key.media_volume_mute}
        kb = self._keyboard()
        kb.press(m[cmd])
        kb.release(m[cmd])

    # ---- system -----------------------------------------------------------------
    def lock(self) -> None:
        raise NotImplementedError("lock is not supported on this OS")

    def screenshot(self, directory: str, name: str | None = None) -> str:
        from PIL import ImageGrab
        d = Path(expand(directory))
        d.mkdir(parents=True, exist_ok=True)
        if name is not None and (Path(name).name != name or not name.endswith(".png")):
            raise ValueError("bad screenshot name")
        f = d / (name or time.strftime("loadout-%Y%m%d-%H%M%S.png"))
        ImageGrab.grab(all_screens=True).save(f)
        return str(f)

    def mic_muted(self) -> bool | None:
        return None

    def set_mic_muted(self, muted: bool) -> None:
        raise NotImplementedError("mic control is not supported on this OS")

    def iface_up(self, names: list[str]) -> bool:
        if not names:
            return False
        stats = psutil.net_if_stats()
        wanted = [n.lower() for n in names]
        return any(st.isup and any(w == ifn.lower() or w in ifn.lower() for w in wanted) for ifn, st in stats.items())

    def vpn_auto(self) -> tuple[bool, str | None]:
        """VPN = a tunnel-type interface that is up AND has an IPv4 address.
        (macOS keeps idle utun0-3 for iCloud etc. with IPv6 link-local only, so they don't count.)"""
        try:
            stats, addrs = psutil.net_if_stats(), psutil.net_if_addrs()
        except Exception:  # noqa: BLE001
            return False, None
        for name, st in sorted(stats.items()):
            low = name.lower()
            if not st.isup or any(x in low for x in VPN_IGNORE):
                continue
            if not (low.startswith(VPN_PREFIXES) or any(w in low for w in VPN_WORDS)):
                continue
            for a in addrs.get(name, []):
                if a.family != socket.AF_INET or a.address.startswith(("127.", "169.254.")):
                    continue
                try:
                    if any(ipaddress.ip_address(a.address) in n for n in NOT_VPN_NETS):
                        continue
                except ValueError:
                    continue
                return True, name
        return False, None

    # ---- telemetry ------------------------------------------------------------
    def cpu_ram(self) -> tuple[float, float]:
        return psutil.cpu_percent(interval=None), psutil.virtual_memory().percent

    def temps(self, cfg: dict[str, Any]) -> tuple[float | None, float | None]:
        try:
            t = psutil.sensors_temperatures()  # type: ignore[attr-defined]
        except (AttributeError, OSError):
            return None, None
        for key in ("coretemp", "k10temp", "cpu_thermal", "acpitz"):
            if t.get(key):
                return float(t[key][0].current), None
        return None, None

    def wifi(self) -> dict[str, Any]:
        return {"ssid": None, "signal": None}

    def gateway(self) -> str | None:
        return None

    def ping_ms(self, host: str) -> float | None:
        return None

    def _parse_ping(self, text: str) -> float | None:
        m = _PING_RE.search(text)
        return float(m.group(1).replace(",", ".")) if m else None

    async def now_playing(self) -> dict[str, Any] | None:
        return None

    async def media(self, cmd: str, source: str | None = None) -> None:
        import asyncio
        # off the event loop: a slow OS call must never stall other phones or the broadcasts
        await asyncio.to_thread(self.media_key, {"toggle": "play_pause", "prev": "previous"}.get(cmd, cmd))

    def request_location(self) -> None:  # macOS only
        return None

    # ---- meetings / icons (overridden per OS) ---------------------------------------
    def zoom_state(self) -> str | None:
        return None

    def zoom_set_muted(self, muted: bool) -> bool:
        return False

    def app_icons(self, paths: list[str], size: int = 128) -> dict[str, bytes]:
        """PNG icon bytes for app paths (best effort; missing entries fall back to the built-in glyph)."""
        return {}


class ArtTracker:
    """Fetch artwork once per track. Players often publish artwork a moment after the title, so for a few
    seconds a miss is reported as pending instead of final."""

    GRACE = 6.0

    def __init__(self) -> None:
        self.key: tuple[str, str] | None = None
        self.since = 0.0
        self.done = False

    def want(self, title: str, artist: str) -> bool:
        k = (title, artist)
        if k != self.key:
            self.key, self.since, self.done = k, time.monotonic(), False
        return not self.done

    def result(self, data: bytes | None) -> dict[str, Any]:
        if data:
            self.done = True
            return {"art": data}
        if time.monotonic() - self.since < self.GRACE:
            return {"art_pending": True}
        self.done = True
        return {}



def _same_user(proc_user: str | None, me: str) -> bool:
    if not proc_user:
        return False
    return proc_user.split("\\")[-1].lower() == me.lower()
