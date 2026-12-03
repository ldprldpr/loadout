"""macOS backend: /Applications discovery, `open`, CoreWLAN (needs Location permission for SSID),
macmon temps (optional), MediaRemote via system osascript (works on 15.4+), input-volume mic mute."""
from __future__ import annotations

import json
import os
import plistlib
import re
import shutil
import time
from pathlib import Path
from typing import Any

from .base import Platform, expand, run, spawn

OPEN = "/usr/bin/open"
OSASCRIPT = "/usr/bin/osascript"
ROUTE = "/sbin/route"
PING = "/sbin/ping"
SCREENCAPTURE = "/usr/sbin/screencapture"

_NOW_PLAYING_JXA = r"""
ObjC.import('Foundation');
function run() {
  try {
    const b = $.NSBundle.bundleWithPath('/System/Library/PrivateFrameworks/MediaRemote.framework/');
    b.load;
    const R = $.NSClassFromString('MRNowPlayingRequest');
    const item = R.localNowPlayingItem;
    if (!item || item.isNil()) return '{}';
    const info = item.nowPlayingInfo;
    const g = k => { const v = info.valueForKey(k); return (v && !v.isNil()) ? ObjC.unwrap(v) : null; };
    let app = null;
    try { app = ObjC.unwrap(R.localNowPlayingPlayerPath.client.displayName); } catch (e) {}
    return JSON.stringify({
      title: g('kMRMediaRemoteNowPlayingInfoTitle'), artist: g('kMRMediaRemoteNowPlayingInfoArtist'),
      dur: g('kMRMediaRemoteNowPlayingInfoDuration'), pos: g('kMRMediaRemoteNowPlayingInfoElapsedTime'),
      rate: g('kMRMediaRemoteNowPlayingInfoPlaybackRate'), app: app });
  } catch (e) { return JSON.stringify({ err: String(e) }); }
}
"""

_SPOTIFY_AS = (
    'if application "Spotify" is running then\n'
    ' tell application "Spotify" to return (name of current track) & "\t" & (artist of current track) & "\t" & '
    '(player position as string) & "\t" & ((duration of current track) / 1000 as string) & "\t" & (player state as string)\n'
    'end if'
)


# NX_KEYTYPE_* codes for the hardware media keys (IOKit/hidsystem/ev_keymap.h)
NX_KEYS = {"play_pause": 16, "next": 17, "previous": 18, "volume_up": 0, "volume_down": 1, "mute": 7}


def _on_main(fn: Any, timeout: float = 3.0) -> Any:
    """Run fn on the Cocoa main thread. AppKit and the keyboard-layout (TIS/TSM) APIs abort the whole
    process when called from another thread on recent macOS, which is what crashed media/hotkey keys."""
    import threading

    from Foundation import NSThread  # type: ignore[import-not-found]
    if NSThread.isMainThread():
        return fn()
    from PyObjCTools import AppHelper  # type: ignore[import-not-found]
    done, box = threading.Event(), {}

    def wrap() -> None:
        try:
            box["r"] = fn()
        except BaseException as e:  # noqa: BLE001 - re-raised on the calling thread
            box["e"] = e
        finally:
            done.set()

    AppHelper.callAfter(wrap)
    if not done.wait(timeout):
        raise TimeoutError("macOS main thread busy")
    if "e" in box:
        raise box["e"]
    return box.get("r")


def _post_media_key(code: int) -> None:
    """Post a system-defined media key press+release, exactly like the keyboard's F7-F12 keys."""
    import Quartz  # type: ignore[import-not-found]
    from AppKit import NSEvent  # type: ignore[import-not-found]
    for down in (True, False):
        state = 0xA if down else 0xB
        ev = NSEvent.otherEventWithType_location_modifierFlags_timestamp_windowNumber_context_subtype_data1_data2_(
            14, (0, 0), state << 8, 0, 0, None, 8, (code << 16) | (state << 8), -1)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev.CGEvent())


class MacPlatform(Platform):
    name = "macos"

    def __init__(self) -> None:
        super().__init__()
        self._last_input_vol = 75
        self._np_cache: tuple[float, dict[str, Any] | None] = (0.0, None)

    def discover_apps(self) -> list[dict[str, str]]:
        roots = [Path("/Applications"), Path("/Applications/Utilities"), Path("/System/Applications"),
                 Path("/System/Applications/Utilities"), Path.home() / "Applications"]
        apps, seen = [], set()
        for r in roots:
            if not r.is_dir():
                continue
            for p in sorted(r.glob("*.app")):
                if p.stem.lower() in seen:
                    continue
                seen.add(p.stem.lower())
                proc = ""
                try:
                    with open(p / "Contents" / "Info.plist", "rb") as fh:
                        info = plistlib.load(fh)
                    proc = str(info.get("CFBundleExecutable", ""))[:128]
                except (OSError, plistlib.InvalidFileException, ValueError):
                    pass
                apps.append({"name": p.stem, "path": str(p), "process": proc})
                if len(apps) >= 400:
                    return apps
        return apps

    def launch_app(self, a: dict[str, Any]) -> None:
        if a.get("bundle_id"):
            spawn([OPEN, "-b", a["bundle_id"]])
            return
        path = expand(a["path"])
        if not os.path.isabs(path) or not os.path.exists(path):
            raise FileNotFoundError("app path not found")
        if path.endswith(".app"):
            argv = [OPEN, "-a", path]
            if a.get("args"):
                argv += ["--args", *a["args"]]
            spawn(argv)
        else:
            spawn([path, *a.get("args", [])], cwd=os.path.dirname(path))

    def lock(self) -> None:
        self.hotkey("ctrl+cmd+q")  # system lock-screen shortcut; needs Accessibility permission

    # ---- keys: always on the main thread --------------------------------------
    def hotkey(self, keys: str) -> None:
        _on_main(lambda: Platform.hotkey(self, keys))

    def media_key(self, cmd: str) -> None:
        if cmd not in NX_KEYS:
            raise ValueError("unknown media key")
        _on_main(lambda: _post_media_key(NX_KEYS[cmd]))

    def screenshot(self, directory: str) -> str:
        d = Path(expand(directory))
        d.mkdir(parents=True, exist_ok=True)
        f = d / time.strftime("loadout-%Y%m%d-%H%M%S.png")
        cp = run([SCREENCAPTURE, "-x", str(f)], timeout=15)
        if cp.returncode != 0 or not f.exists():
            raise OSError("screencapture failed (grant Screen Recording to Loadout)")
        return str(f)

    # ---- mic: input volume 0 acts as mute -------------------------------------
    def mic_muted(self) -> bool | None:
        try:
            v = run([OSASCRIPT, "-e", "input volume of (get volume settings)"], timeout=3).stdout.strip()
            return int(v) == 0
        except (OSError, ValueError):
            return None

    def set_mic_muted(self, muted: bool) -> None:
        if muted:
            cur = run([OSASCRIPT, "-e", "input volume of (get volume settings)"], timeout=3).stdout.strip()
            if cur.isdigit() and int(cur) > 0:
                self._last_input_vol = int(cur)
            vol = 0
        else:
            vol = max(10, min(100, self._last_input_vol))
        run([OSASCRIPT, "-e", f"set volume input volume {int(vol)}"], timeout=3)

    # ---- Wi-Fi via CoreWLAN ----------------------------------------------------
    def request_location(self) -> None:
        """Must be called on the main (GUI) thread. SSID is hidden without Location permission."""
        try:
            import CoreLocation  # type: ignore[import-not-found]
            self._loc = CoreLocation.CLLocationManager.alloc().init()
            self._loc.requestWhenInUseAuthorization()
        except Exception:  # noqa: BLE001 - pyobjc missing; SSID just shows as Wi-Fi
            pass

    def wifi(self) -> dict[str, Any]:
        try:
            import CoreWLAN  # type: ignore[import-not-found]
            iface = CoreWLAN.CWWiFiClient.sharedWiFiClient().interface()
            if iface is None:
                return {"ssid": None, "signal": None}
            ssid = iface.ssid()
            rssi = iface.rssiValue()
            return {"ssid": str(ssid)[:64] if ssid else "Wi-Fi", "signal": f"{int(rssi)} dBm" if rssi else None}
        except Exception:  # noqa: BLE001
            return {"ssid": None, "signal": None}

    def gateway(self) -> str | None:
        try:
            out = run([ROUTE, "-n", "get", "default"], timeout=4).stdout
        except OSError:
            return None
        m = re.search(r"gateway:\s*(\d{1,3}(?:\.\d{1,3}){3})", out)
        return m.group(1) if m else None

    def ping_ms(self, host: str) -> float | None:
        if not re.fullmatch(r"\d{1,3}(?:\.\d{1,3}){3}", host or ""):
            return None
        try:
            return self._parse_ping(run([PING, "-c", "1", "-t", "1", host], timeout=3).stdout)
        except OSError:
            return None

    # ---- temps via macmon (optional, sudoless) ---------------------------------
    def temps(self, cfg: dict[str, Any]) -> tuple[float | None, float | None]:
        if not cfg["integrations"].get("macmon", True):
            return None, None
        exe = next((p for p in ("/opt/homebrew/bin/macmon", "/usr/local/bin/macmon") if os.path.exists(p)), None) \
            or shutil.which("macmon")
        if not exe:
            return None, None
        try:
            out = run([exe, "pipe", "-s", "1", "-i", "500"], timeout=5).stdout.strip().splitlines()
            d = json.loads(out[-1]) if out else {}
            t = d.get("temp", {})
            return _num(t.get("cpu_temp_avg")), _num(t.get("gpu_temp_avg"))
        except (OSError, ValueError, json.JSONDecodeError, IndexError):
            return None, None

    # ---- now playing ------------------------------------------------------------
    async def now_playing(self) -> dict[str, Any] | None:
        import asyncio
        return await asyncio.to_thread(self._now_playing_sync)

    def _now_playing_sync(self) -> dict[str, Any] | None:
        try:
            raw = run([OSASCRIPT, "-l", "JavaScript", "-e", _NOW_PLAYING_JXA], timeout=4).stdout.strip()
            d = json.loads(raw or "{}")
        except (OSError, json.JSONDecodeError):
            d = {}
        if d.get("title"):
            return {"title": str(d["title"])[:120], "artist": str(d.get("artist") or "")[:120],
                    "app": str(d.get("app") or "Media")[:24], "pos": _num(d.get("pos")) or 0,
                    "dur": _num(d.get("dur")) or 0, "playing": (_num(d.get("rate")) or 0) > 0, "sources": []}
        try:  # fallback: Spotify's AppleScript dictionary (needs Automation permission)
            out = run([OSASCRIPT, "-e", _SPOTIFY_AS], timeout=4).stdout.strip()
        except OSError:
            return None
        parts = out.split("\t")
        if len(parts) == 5:
            return {"title": parts[0][:120], "artist": parts[1][:120], "app": "Spotify", "pos": _num(parts[2]) or 0,
                    "dur": _num(parts[3]) or 0, "playing": parts[4] == "playing", "sources": ["Spotify"]}
        return None


def _num(v: Any) -> float | None:
    try:
        return float(str(v).replace(",", "."))
    except (TypeError, ValueError):
        return None
