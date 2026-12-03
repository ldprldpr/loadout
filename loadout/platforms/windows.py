"""Windows backend: Start Menu discovery, netsh Wi-Fi, LibreHardwareMonitor temps, GSMTC media,
Core Audio mic mute, LockWorkStation. Helper binaries are called by absolute System32 path."""
from __future__ import annotations

import base64
import ctypes
import json
import os
import re
import urllib.request
from pathlib import Path
from typing import Any

from .base import ArtTracker, Platform, expand, run, spawn

SYS32 = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"
POWERSHELL = str(SYS32 / "WindowsPowerShell" / "v1.0" / "powershell.exe")
NETSH = str(SYS32 / "netsh.exe")
ROUTE = str(SYS32 / "ROUTE.EXE")
PING = str(SYS32 / "PING.EXE")

# Shortcut paths are passed on stdin as JSON, never interpolated into the script text.
_RESOLVE_PS = (
    "$ErrorActionPreference='SilentlyContinue';"
    "$p=[Console]::In.ReadToEnd()|ConvertFrom-Json;$s=New-Object -ComObject WScript.Shell;"
    "$p|ForEach-Object{[pscustomobject]@{p=$_;t=$s.CreateShortcut($_).TargetPath}}|ConvertTo-Json -Compress"
)


# High-resolution shell icons (IShellItemImageFactory, same as Explorer) -> PNG, alpha preserved by reading the
# DIB section top-down with GetDIBits. Paths arrive on stdin as JSON; output is JSON {path: base64 PNG}.
_ICONS_PS = r"""
$ErrorActionPreference='Stop'
Add-Type -ReferencedAssemblies System.Drawing -TypeDefinition @'
using System; using System.Drawing; using System.Drawing.Imaging; using System.IO; using System.Runtime.InteropServices;
[ComImport, Guid("bcc18b79-ba16-442f-80c4-8a59c30c463b"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
interface IShellItemImageFactory { [PreserveSig] int GetImage(LSz size, int flags, out IntPtr phbm); }
[StructLayout(LayoutKind.Sequential)] struct LSz { public int cx; public int cy; }
[StructLayout(LayoutKind.Sequential)] struct BMP { public int t; public int w; public int h; public int wb; public ushort p; public ushort bpp; public IntPtr bits; }
[StructLayout(LayoutKind.Sequential)] struct BIH { public int sz; public int w; public int h; public ushort pl; public ushort bc; public int comp; public int si; public int x; public int y; public int cu; public int ci; }
public static class LoadoutIcons {
  [DllImport("shell32.dll", CharSet=CharSet.Unicode, PreserveSig=false)]
  static extern void SHCreateItemFromParsingName(string p, IntPtr bc, [MarshalAs(UnmanagedType.LPStruct)] Guid riid, [MarshalAs(UnmanagedType.Interface)] out IShellItemImageFactory f);
  [DllImport("gdi32.dll")] static extern bool DeleteObject(IntPtr h);
  [DllImport("gdi32.dll")] static extern int GetObject(IntPtr h, int c, out BMP b);
  [DllImport("gdi32.dll")] static extern int GetDIBits(IntPtr dc, IntPtr bm, uint s, uint n, [Out] byte[] px, ref BIH bi, uint u);
  [DllImport("user32.dll")] static extern IntPtr GetDC(IntPtr w);
  [DllImport("user32.dll")] static extern int ReleaseDC(IntPtr w, IntPtr dc);
  public static string Png(string path, int size) {
    IShellItemImageFactory f;
    SHCreateItemFromParsingName(path, IntPtr.Zero, typeof(IShellItemImageFactory).GUID, out f);
    IntPtr hb;
    if (f.GetImage(new LSz { cx = size, cy = size }, 0x1, out hb) != 0) return null;
    try {
      BMP b; GetObject(hb, Marshal.SizeOf(typeof(BMP)), out b);
      int w = b.w, h = b.h; if (w <= 0 || h <= 0 || w > 512 || h > 512) return null;
      var bi = new BIH { sz = 40, w = w, h = -h, pl = 1, bc = 32 };
      var px = new byte[w * h * 4]; IntPtr dc = GetDC(IntPtr.Zero);
      try { if (GetDIBits(dc, hb, 0, (uint)h, px, ref bi, 0) == 0) return null; } finally { ReleaseDC(IntPtr.Zero, dc); }
      bool alpha = false; for (int i = 3; i < px.Length; i += 4) if (px[i] != 0) { alpha = true; break; }
      if (!alpha) for (int i = 3; i < px.Length; i += 4) px[i] = 255;
      using (var bmp = new Bitmap(w, h, PixelFormat.Format32bppPArgb)) {
        var d = bmp.LockBits(new Rectangle(0, 0, w, h), ImageLockMode.WriteOnly, PixelFormat.Format32bppPArgb);
        for (int y = 0; y < h; y++) Marshal.Copy(px, y * w * 4, d.Scan0 + y * d.Stride, w * 4);
        bmp.UnlockBits(d);
        using (var ms = new MemoryStream()) { bmp.Save(ms, ImageFormat.Png); return Convert.ToBase64String(ms.ToArray()); }
      }
    } finally { DeleteObject(hb); }
  }
}
'@
$paths=[Console]::In.ReadToEnd()|ConvertFrom-Json
$o=@{}
foreach($p in $paths){ try { $b=[LoadoutIcons]::Png([string]$p, SIZE); if($b){$o[[string]$p]=$b} } catch {} }
$o|ConvertTo-Json -Compress
"""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):  # type: ignore[no-untyped-def]
        return None  # LHM is localhost-only; never follow it anywhere else


class WindowsPlatform(Platform):
    name = "windows"

    def discover_apps(self) -> list[dict[str, str]]:
        roots = [Path(os.environ.get("ProgramData", r"C:\ProgramData")) / r"Microsoft\Windows\Start Menu\Programs",
                 Path(os.environ.get("APPDATA", "")) / r"Microsoft\Windows\Start Menu\Programs"]
        lnks: list[str] = []
        for r in roots:
            if r.is_dir():
                for p in r.rglob("*.lnk"):
                    n = p.stem.lower()
                    if any(x in n for x in ("uninstall", "readme", "help", "documentation", "release notes")):
                        continue
                    lnks.append(str(p))
                    if len(lnks) >= 400:
                        break
        targets: dict[str, str] = {}
        if lnks:
            try:
                cp = run([POWERSHELL, "-NoProfile", "-NonInteractive", "-Command", _RESOLVE_PS],
                         timeout=20, stdin=json.dumps(lnks))
                data = json.loads(cp.stdout or "[]")
                for row in data if isinstance(data, list) else [data]:
                    if isinstance(row, dict) and isinstance(row.get("t"), str):
                        targets[row.get("p", "")] = row["t"]
            except (OSError, ValueError, json.JSONDecodeError):
                pass
        apps, seen = [], set()
        for l in sorted(lnks, key=lambda x: Path(x).stem.lower()):
            name = Path(l).stem
            if name.lower() in seen:
                continue
            seen.add(name.lower())
            t = targets.get(l, "")
            apps.append({"name": name, "path": l, "process": Path(t).name if t.lower().endswith(".exe") else ""})
        return apps

    def launch_app(self, a: dict[str, Any]) -> None:
        path = expand(a["path"])
        if not os.path.isabs(path) or not os.path.exists(path):
            raise FileNotFoundError("app path not found")
        if path.lower().endswith((".lnk", ".url", ".appref-ms")):
            # security: PC-side configured shortcut
            os.startfile(path)  # type: ignore[attr-defined]  # nosec B606
        else:
            spawn([path, *a.get("args", [])], cwd=os.path.dirname(path))

    _vpn_cache: tuple[float, bool, str | None] = (0.0, False, None)

    def vpn_auto(self) -> tuple[bool, str | None]:
        import time
        from .base import VPN_IGNORE, VPN_WORDS
        t, up, name = self._vpn_cache
        if time.monotonic() - t < 20:
            return up, name
        up, name = super().vpn_auto()
        if not up:
            try:
                cp = run([POWERSHELL, "-NoProfile", "-NonInteractive", "-Command",
                          "Get-NetAdapter | Where-Object Status -eq 'Up' | "
                          "Select-Object Name,InterfaceDescription | ConvertTo-Json -Compress"], timeout=10)
                rows = json.loads(cp.stdout or "[]")
                for r in rows if isinstance(rows, list) else [rows]:
                    desc = f"{r.get('Name', '')} {r.get('InterfaceDescription', '')}".lower()
                    if any(w in desc for w in VPN_WORDS) and not any(x in desc for x in VPN_IGNORE):
                        up, name = True, str(r.get("Name", "VPN"))[:32]
                        break
            except (OSError, ValueError, json.JSONDecodeError, AttributeError):
                pass
        self._vpn_cache = (time.monotonic(), up, name)
        return up, name

    def lock(self) -> None:
        if not ctypes.windll.user32.LockWorkStation():  # type: ignore[attr-defined]
            raise OSError("LockWorkStation failed")

    # ---- Wi-Fi / network ------------------------------------------------------
    def wifi(self) -> dict[str, Any]:
        try:
            out = run([NETSH, "wlan", "show", "interfaces"], timeout=5).stdout
        except OSError:
            return {"ssid": None, "signal": None}
        ssid = None
        sig = None
        for line in out.splitlines():
            m = re.match(r"^\s*SSID\s*:\s*(.+)$", line)  # label is 'SSID' in all locales; BSSID excluded
            if m and ssid is None:
                ssid = m.group(1).strip()[:64]
            m2 = re.search(r":\s*(\d{1,3})\s*%\s*$", line)  # the only percentage line is signal quality
            if m2 and sig is None:
                sig = f"{m2.group(1)}%"
        return {"ssid": ssid, "signal": sig}

    def gateway(self) -> str | None:
        try:
            # security: "0.0.0.0" here is the route-table filter argument, not a socket bind
            out = run([ROUTE, "print", "-4", "0.0.0.0"], timeout=5).stdout  # nosec B104
        except OSError:
            return None
        for line in out.splitlines():
            # security: parses route table text; not a bind
            m = re.match(r"^\s*0\.0\.0\.0\s+0\.0\.0\.0\s+(\d{1,3}(?:\.\d{1,3}){3})\s", line)
            if m:
                return m.group(1)
        return None

    def ping_ms(self, host: str) -> float | None:
        if not re.fullmatch(r"\d{1,3}(?:\.\d{1,3}){3}", host or ""):
            return None
        try:
            return self._parse_ping(run([PING, "-n", "1", "-w", "1000", host], timeout=4).stdout)
        except OSError:
            return None

    # ---- temps via LibreHardwareMonitor (localhost only, validated in config) ----
    def temps(self, cfg: dict[str, Any]) -> tuple[float | None, float | None]:
        url = cfg["integrations"]["lhm_url"]
        try:
            opener = urllib.request.build_opener(_NoRedirect)
            # security: config pins to http://127.0.0.1 / localhost
            with opener.open(url, timeout=2) as r:  # nosec B310
                tree = json.loads(r.read(2_000_000))
        except (OSError, ValueError):
            return None, None
        cpu = gpu = None

        def walk(node: dict[str, Any], hw: str) -> None:
            nonlocal cpu, gpu
            text = str(node.get("Text", ""))
            val = str(node.get("Value", ""))
            here = hw
            if node.get("ImageURL", "").endswith(("cpu.png",)) or "cpu" in text.lower() and not hw:
                here = "cpu"
            if "gpu" in node.get("ImageURL", "").lower() or text.lower().startswith(("nvidia", "amd radeon", "intel(r) arc")):
                here = "gpu"
            m = re.match(r"^\s*([\d.,]+)\s*°C", val)
            if m:
                v = float(m.group(1).replace(",", "."))
                if here == "cpu" and cpu is None and re.search(r"package|tctl|tdie|core average|cpu", text, re.I):
                    cpu = v
                if here == "gpu" and gpu is None and re.search(r"gpu core|core|hot ?spot", text, re.I):
                    gpu = v
            for ch in node.get("Children", []) or []:
                if isinstance(ch, dict):
                    walk(ch, here)

        if isinstance(tree, dict):
            walk(tree, "")
        return cpu, gpu

    # ---- media: Global System Media Transport Controls ------------------------
    async def _manager(self):
        from winrt.windows.media.control import GlobalSystemMediaTransportControlsSessionManager as M
        return await M.request_async()

    _art = ArtTracker()

    async def _thumbnail(self, props: Any) -> bytes | None:
        try:
            ref = props.thumbnail
            if ref is None:
                return None
            from winrt.windows.storage.streams import Buffer, InputStreamOptions
            stream = await ref.open_read_async()
            size = int(stream.size)
            if not 0 < size <= 2 * 1024 * 1024:
                return None
            buf = Buffer(size)
            res = await stream.read_async(buf, size, InputStreamOptions.READ_AHEAD)
            try:
                return bytes(memoryview(res))  # pywinrt IBuffer supports the buffer protocol
            except TypeError:
                return bytes(memoryview(buf))[: int(res.length)]
        except Exception:  # noqa: BLE001 - artwork is optional
            return None

    def app_icons(self, paths: list[str], size: int = 128) -> dict[str, bytes]:
        paths = [p for p in paths if os.path.isabs(p) and os.path.exists(p)][:400]
        if not paths:
            return {}
        try:
            cp = run([POWERSHELL, "-NoProfile", "-NonInteractive", "-Command",
                      _ICONS_PS.replace("SIZE", str(int(size)))], timeout=90, stdin=json.dumps(paths),
                     max_out=64 * 1024 * 1024)
            data = json.loads(cp.stdout or "{}")
        except (OSError, ValueError, json.JSONDecodeError):
            return {}
        out: dict[str, bytes] = {}
        if isinstance(data, dict):
            for p, b in data.items():
                if p in paths and isinstance(b, str):
                    try:
                        out[p] = base64.b64decode(b, validate=True)
                    except ValueError:
                        continue
        return out

    async def now_playing(self) -> dict[str, Any] | None:
        try:
            mgr = await self._manager()
        except Exception:  # noqa: BLE001 - WinRT not available / old Windows build
            return None
        sessions = list(mgr.get_sessions())
        cur = mgr.get_current_session()
        if not cur and sessions:
            cur = sessions[0]
        if not cur:
            return None
        props = await cur.try_get_media_properties_async()
        tl = cur.get_timeline_properties()
        pb = cur.get_playback_info()
        app = cur.source_app_user_model_id or ""
        title, artist = (props.title or "")[:120], (props.artist or "")[:120]
        extra: dict[str, Any] = {}
        if title and self._art.want(title, artist):
            extra = self._art.result(await self._thumbnail(props))
        return {
            **extra,
            "title": title, "artist": artist,
            "app": _app_label(app), "pos": tl.position.total_seconds() if tl else 0,
            "dur": tl.end_time.total_seconds() if tl else 0,
            "playing": int(pb.playback_status) == 4 if pb else False,
            "sources": [_app_label(s.source_app_user_model_id or "") for s in sessions][:5],
        }

    async def media(self, cmd: str, source: str | None = None) -> None:
        try:
            mgr = await self._manager()
            sessions = list(mgr.get_sessions())
            cur = mgr.get_current_session()
            if source:
                for s in sessions:
                    if _app_label(s.source_app_user_model_id or "") == source:
                        cur = s
            if cur and cmd in ("toggle", "next", "prev"):
                fn = {"toggle": cur.try_toggle_play_pause_async, "next": cur.try_skip_next_async,
                      "prev": cur.try_skip_previous_async}[cmd]
                await fn()
                return
        except Exception:  # noqa: BLE001 - fall back to media keys
            pass
        await super().media(cmd, source)

    # ---- microphone via Core Audio (pycaw) -------------------------------------
    def _mic_endpoint(self):
        import comtypes
        from comtypes import CLSCTX_ALL
        from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume
        comtypes.CoInitialize()
        dev = AudioUtilities.GetMicrophone()
        if dev is None:
            raise OSError("no microphone")
        iface = dev.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
        return iface.QueryInterface(IAudioEndpointVolume)

    def mic_muted(self) -> bool | None:
        try:
            return bool(self._mic_endpoint().GetMute())
        except Exception:  # noqa: BLE001
            return None

    def set_mic_muted(self, muted: bool) -> None:
        self._mic_endpoint().SetMute(1 if muted else 0, None)


def _app_label(aumid: str) -> str:
    a = aumid.lower()
    if "spotify" in a:
        return "Spotify"
    if "chrome" in a:
        return "Chrome"
    if "msedge" in a or "edge" in a:
        return "Edge"
    if "firefox" in a:
        return "Firefox"
    return (aumid.split("!")[0].split(".")[0] or "Media")[:24]
