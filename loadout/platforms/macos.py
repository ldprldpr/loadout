"""macOS backend: /Applications discovery, `open`, CoreWLAN (needs Location permission for SSID),
macmon temps (optional), MediaRemote via system osascript (works on 15.4+), input-volume mic mute."""
from __future__ import annotations

import base64
import json
import os
import plistlib
import re
import shutil
import tempfile
import time
from pathlib import Path
from typing import Any

from .base import ArtTracker, Platform, expand, run, spawn

OPEN = "/usr/bin/open"
OSASCRIPT = "/usr/bin/osascript"
ROUTE = "/sbin/route"
PING = "/sbin/ping"
SCREENCAPTURE = "/usr/sbin/screencapture"
SIPS = "/usr/bin/sips"
MAX_ART_B64 = 2_900_000  # ~2 MB of image data

_NOW_PLAYING_JXA = r"""
ObjC.import('Foundation');
function run(argv) {
  try {
    const b = $.NSBundle.bundleWithPath('/System/Library/PrivateFrameworks/MediaRemote.framework/');
    b.load;
    const R = $.NSClassFromString('MRNowPlayingRequest');
    const item = R.localNowPlayingItem;
    if (!item || item.isNil()) return '{}';
    const info = item.nowPlayingInfo;
    const g = k => { const v = info.valueForKey(k); return (v && !v.isNil()) ? ObjC.unwrap(v) : null; };
    let app = null, art = null;
    if (argv.length && argv[0] === 'art') {
      try {
        const a = info.valueForKey('kMRMediaRemoteNowPlayingInfoArtworkData');
        if (a && !a.isNil() && a.length <= 2097152) art = ObjC.unwrap(a.base64EncodedStringWithOptions(0));
      } catch (e) {}
    }
    try { app = ObjC.unwrap(R.localNowPlayingPlayerPath.client.displayName); } catch (e) {}
    return JSON.stringify({
      title: g('kMRMediaRemoteNowPlayingInfoTitle'), artist: g('kMRMediaRemoteNowPlayingInfoArtist'),
      dur: g('kMRMediaRemoteNowPlayingInfoDuration'), pos: g('kMRMediaRemoteNowPlayingInfoElapsedTime'),
      rate: g('kMRMediaRemoteNowPlayingInfoPlaybackRate'), app: app, art: art });
  } catch (e) { return JSON.stringify({ err: String(e) }); }
}
"""

_SPOTIFY_AS = (
    'if application "Spotify" is running then\n'
    ' tell application "Spotify" to return (name of current track) & "\t" & (artist of current track) & "\t" & '
    '(player position as string) & "\t" & ((duration of current track) / 1000 as string) & "\t" & (player state as string)'
    ' & "\t" & (artwork url of current track)\n'
    'end if'
)


_ZOOM_AS = (
    'tell application "System Events"\n'
    ' if not (exists process "zoom.us") then return "none"\n'
    ' tell process "zoom.us"\n'
    '  if not (exists menu bar item "Meeting" of menu bar 1) then return "none"\n'
    '  set m to menu 1 of menu bar item "Meeting" of menu bar 1\n'
    '  if exists (menu item "Mute audio" of m) then return "live"\n'
    '  if exists (menu item "Unmute audio" of m) then return "muted"\n'
    ' end tell\n'
    'end tell\n'
    'return "none"'
)
# Fixed scripts selected by a boolean: nothing from the phone is ever interpolated into AppleScript.
_ZOOM_CLICK = {
    True: 'tell application "System Events" to tell process "zoom.us" to click menu item "Mute audio" of '
          'menu 1 of menu bar item "Meeting" of menu bar 1',
    False: 'tell application "System Events" to tell process "zoom.us" to click menu item "Unmute audio" of '
           'menu 1 of menu bar item "Meeting" of menu bar 1',
}


def _icons_appkit(paths: list[str], size: int) -> dict[str, bytes]:
    """Render Finder icons with NSWorkspace into PNGs. Must run on the main thread."""
    from AppKit import (NSBitmapImageRep, NSDeviceRGBColorSpace, NSGraphicsContext,  # type: ignore[import-not-found]
                        NSWorkspace)
    ws = NSWorkspace.sharedWorkspace()
    out: dict[str, bytes] = {}
    for p in paths:
        try:
            img = ws.iconForFile_(p)
            rep = NSBitmapImageRep.alloc().initWithBitmapDataPlanes_pixelsWide_pixelsHigh_bitsPerSample_samplesPerPixel_hasAlpha_isPlanar_colorSpaceName_bytesPerRow_bitsPerPixel_(
                None, size, size, 8, 4, True, False, NSDeviceRGBColorSpace, 0, 0)
            ctx = NSGraphicsContext.graphicsContextWithBitmapImageRep_(rep)
            NSGraphicsContext.saveGraphicsState()
            NSGraphicsContext.setCurrentContext_(ctx)
            img.drawInRect_fromRect_operation_fraction_(((0, 0), (size, size)), ((0, 0), (0, 0)), 2, 1.0)
            ctx.flushGraphics()
            NSGraphicsContext.restoreGraphicsState()
            data = rep.representationUsingType_properties_(4, {})  # 4 = PNG
            if data is not None:
                out[p] = bytes(data)
        except Exception:  # noqa: BLE001 - one odd bundle must not stop the rest
            continue
    return out


def _icon_sips(app: str, size: int) -> bytes | None:
    """Fallback: convert the bundle's .icns with sips (no AppKit needed)."""
    try:
        with open(os.path.join(app, "Contents", "Info.plist"), "rb") as fh:
            name = str(plistlib.load(fh).get("CFBundleIconFile") or "")
    except (OSError, plistlib.InvalidFileException, ValueError):
        return None
    if not name or "/" in name or ".." in name:
        return None
    icns = os.path.join(app, "Contents", "Resources", name if name.endswith(".icns") else name + ".icns")
    if not os.path.isfile(icns):
        return None
    with tempfile.TemporaryDirectory() as td:
        out = os.path.join(td, "i.png")
        cp = run([SIPS, "-s", "format", "png", "-Z", str(size), icns, "--out", out], timeout=10)
        if cp.returncode != 0 or not os.path.isfile(out):
            return None
        with open(out, "rb") as fh:
            return fh.read(1_000_000)


# Direct player control first (reliable, no synthetic key events). Fixed scripts chosen by (app, cmd).
_PLAYER_AS: dict[tuple[str, str], str] = {}
for _app in ("Spotify", "Music"):
    for _cmd, _verb in (("play_pause", "playpause"), ("next", "next track"), ("previous", "previous track")):
        _PLAYER_AS[(_app, _cmd)] = (f'if application "{_app}" is running then\n'
                                    f' tell application "{_app}" to {_verb}\n return "ok"\nend if\nreturn "no"')
_VOLUME_AS = {
    "volume_up": "set v to output volume of (get volume settings)\nset volume output volume (v + 6)\n"
                 "set volume output muted false",
    "volume_down": "set v to output volume of (get volume settings)\nset volume output volume (v - 6)",
    "mute": "set volume output muted (not (output muted of (get volume settings)))",
}
ACCESSIBILITY_MSG = ("Loadout needs Accessibility: System Settings → Privacy & Security → Accessibility. "
                     "After an update, remove Loadout there (–) and add it again")


def _can_post_events(prompt: bool = False) -> bool:
    """Synthetic key events are silently dropped unless Loadout is trusted for Accessibility."""
    try:
        import ApplicationServices as AS  # type: ignore[import-not-found]
        if prompt:
            return bool(AS.AXIsProcessTrustedWithOptions({AS.kAXTrustedCheckOptionPrompt: True}))
        return bool(AS.AXIsProcessTrusted())
    except Exception:  # noqa: BLE001 - can't tell: try anyway
        return True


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
        self._art = ArtTracker()
        self._np_app = ""
        self._ax_prompted = False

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
        if not _can_post_events():
            if not self._ax_prompted:
                self._ax_prompted = True
                _on_main(lambda: _can_post_events(prompt=True))
            raise PermissionError(ACCESSIBILITY_MSG)
        _on_main(lambda: _post_media_key(NX_KEYS[cmd]))

    def _media_sync(self, cmd: str, source: str | None) -> None:
        if cmd in _VOLUME_AS:  # system volume via Standard Additions: no permission needed
            if run([OSASCRIPT, "-e", _VOLUME_AS[cmd]], timeout=4).returncode == 0:
                return
        app = source if source in ("Spotify", "Music") else self._np_app
        for a in ([app] if app in ("Spotify", "Music") else []) + ["Spotify", "Music"]:
            script = _PLAYER_AS.get((a, cmd))
            if not script or (a != app and app):
                continue  # only fall back to a player when we don't know what's playing
            cp = run([OSASCRIPT, "-e", script], timeout=5)
            if cp.returncode == 0 and cp.stdout.strip() == "ok":
                return
        self.media_key(cmd)  # browsers / other players: hardware media key

    async def media(self, cmd: str, source: str | None = None) -> None:
        import asyncio
        await asyncio.to_thread(self._media_sync, {"toggle": "play_pause", "prev": "previous"}.get(cmd, cmd), source)

    def screenshot(self, directory: str, name: str | None = None) -> str:
        d = Path(expand(directory))
        d.mkdir(parents=True, exist_ok=True)
        if name is not None and (Path(name).name != name or not name.endswith(".png")):
            raise ValueError("bad screenshot name")
        f = d / (name or time.strftime("loadout-%Y%m%d-%H%M%S.png"))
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

    def _jxa(self, art: bool) -> dict[str, Any]:
        argv = [OSASCRIPT, "-l", "JavaScript", "-e", _NOW_PLAYING_JXA] + (["art"] if art else [])
        try:
            raw = run(argv, timeout=4, max_out=MAX_ART_B64 + 8192).stdout.strip()
            d = json.loads(raw or "{}")
            return d if isinstance(d, dict) else {}
        except (OSError, json.JSONDecodeError, RecursionError):
            return {}

    def _now_playing_sync(self) -> dict[str, Any] | None:
        d = self._jxa(False)
        self._np_app = ""
        if d.get("title"):
            self._np_app = str(d.get("app") or "")[:24]
            title, artist = str(d["title"])[:120], str(d.get("artist") or "")[:120]
            res = {"title": title, "artist": artist,
                   "app": str(d.get("app") or "Media")[:24], "pos": _num(d.get("pos")) or 0,
                   "dur": _num(d.get("dur")) or 0, "playing": (_num(d.get("rate")) or 0) > 0, "sources": []}
            if self._art.want(title, artist):
                b64 = self._jxa(True).get("art")
                data = None
                if isinstance(b64, str) and len(b64) <= MAX_ART_B64:
                    try:
                        data = base64.b64decode(b64, validate=True)
                    except ValueError:
                        data = None
                res.update(self._art.result(data))
            return res
        try:  # fallback: Spotify's AppleScript dictionary (needs Automation permission)
            out = run([OSASCRIPT, "-e", _SPOTIFY_AS], timeout=4).stdout.strip()
        except OSError:
            return None
        parts = out.split("\t")
        if len(parts) >= 5:
            self._np_app = "Spotify"
            r = {"title": parts[0][:120], "artist": parts[1][:120], "app": "Spotify", "pos": _num(parts[2]) or 0,
                 "dur": _num(parts[3]) or 0, "playing": parts[4] == "playing", "sources": ["Spotify"]}
            if len(parts) >= 6 and parts[5].startswith("https://"):
                r["art_url"] = parts[5][:500]
            return r
        return None

    # ---- Zoom meeting mute (System Events; needs Accessibility) --------------------
    def zoom_state(self) -> str | None:
        try:
            out = run([OSASCRIPT, "-e", _ZOOM_AS], timeout=4).stdout.strip()
        except OSError:
            return None
        return out if out in ("muted", "live") else None

    def zoom_set_muted(self, muted: bool) -> bool:
        try:
            return run([OSASCRIPT, "-e", _ZOOM_CLICK[bool(muted)]], timeout=4).returncode == 0
        except OSError:
            return False

    # ---- real app icons ---------------------------------------------------------------
    def app_icons(self, paths: list[str], size: int = 128) -> dict[str, bytes]:
        paths = [p for p in paths if os.path.isabs(p) and os.path.exists(p)]
        out: dict[str, bytes] = {}
        if paths:
            try:
                out = _on_main(lambda: _icons_appkit(paths, size), timeout=3 + 0.05 * len(paths)) or {}
            except Exception:  # noqa: BLE001 - AppKit missing / main thread busy: use sips
                out = {}
        for p in paths:
            if p not in out and p.endswith(".app"):
                data = _icon_sips(p, size)
                if data:
                    out[p] = data
        return out


def _num(v: Any) -> float | None:
    try:
        return float(str(v).replace(",", "."))
    except (TypeError, ValueError):
        return None
