"""Configuration: locations, defaults, schema validation, atomic persistence.

Security model: everything that can *execute* lives in ``config.json`` on the PC and
can only be edited on the PC. The phone may rearrange which existing action IDs sit
on which key and change cosmetics; it can never author an action.
"""
from __future__ import annotations

import copy
import ipaddress
import json
import os
import re
import sys
import tempfile
import threading
from pathlib import Path
from typing import Any

APP_NAME = "Loadout"

HEX_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")
ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,47}$")
TZ_RE = re.compile(r"^(?:UTC|[A-Za-z]+(?:/[A-Za-z0-9_+\-]+){1,2})$")
KEYS_RE = re.compile(r"^[a-z0-9]+(?:\+[a-z0-9]+){0,4}$")

THEMES = {"midnight", "graphite", "ocean", "ember", "forest", "light"}
KEY_STYLES = {"solid", "tinted", "outline"}
GRIDS = {"4x2", "5x2", "6x2", "4x3", "5x3", "6x3"}
SIDES = {"left", "right", "off"}
WIDGETS = ("weather", "wifi", "ip", "temp", "wc", "pomo", "np")
MEDIA_CMDS = {"play_pause", "next", "previous", "volume_up", "volume_down", "mute"}
ICONS = {
    "app", "globe", "term", "code", "bug", "chat", "shield", "music", "mic", "folder", "lock",
    "video", "tv", "pad", "net", "note", "users", "calc", "cam", "mail", "bolt", "cast", "moon",
    "sun", "play", "key", "flag", "box", "wifi",
}
ACTION_TYPES = {"app", "url", "hotkey", "media", "shell", "toggle", "lock", "screenshot", "evidence", "macro"}
DIM_MINUTES = (0, 1, 2, 5, 10)
REPO_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})/[A-Za-z0-9._-]{1,100}$")
DEFAULT_SHOT_DIR = "~/Downloads"
LEGACY_SHOT_DIR = "~/Pictures/Loadout"
EVIDENCE_DEFAULT = {"type": "evidence", "name": "Evidence", "icon": "flag", "color": "#993556",
                    "dir": DEFAULT_SHOT_DIR}
TOGGLE_KINDS = {"mic", "vpn", "custom"}

MAX_PAGES = 6
SLOTS_PER_PAGE = 18
MAX_MACRO_STEPS = 20
MAX_WAIT_MS = 30_000
MAX_ARGV = 32
MAX_ARG_LEN = 1024


class ConfigError(ValueError):
    """Raised when config.json (PC side) is invalid. Message is shown in the PC window."""


def app_dir() -> Path:
    override = os.environ.get("LOADOUT_HOME")
    if override:
        base = Path(override)
    elif sys.platform == "win32":
        base = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming")) / APP_NAME
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support" / APP_NAME
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / APP_NAME
    base.mkdir(parents=True, exist_ok=True)
    if os.name == "posix":
        os.chmod(base, 0o700)
    return base


def atomic_write(path: Path, data: str | bytes, mode: int = 0o600) -> None:
    """Write via temp file + rename so a crash never leaves a half-written file.

    On POSIX the file is created 0600 *before* data is written (no permission race).
    On Windows the per-user %APPDATA% ACL already restricts access to the user.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = data.encode("utf-8") if isinstance(data, str) else data
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        if os.name == "posix":
            os.fchmod(fd, mode)
        with os.fdopen(fd, "wb") as fh:
            fh.write(raw)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


# --------------------------------------------------------------------------- defaults

def default_config() -> dict[str, Any]:
    is_win = sys.platform == "win32"
    is_mac = sys.platform == "darwin"
    if is_win:
        term = {"type": "app", "name": "Terminal", "icon": "term", "color": "#444441",
                "path": r"C:\Windows\System32\cmd.exe", "process": "cmd.exe"}
        files = {"type": "app", "name": "Files", "icon": "folder", "color": "#854F0B",
                 "path": r"C:\Windows\explorer.exe", "process": "explorer.exe"}
    elif is_mac:
        term = {"type": "app", "name": "Terminal", "icon": "term", "color": "#444441",
                "path": "/System/Applications/Utilities/Terminal.app", "process": "Terminal"}
        files = {"type": "app", "name": "Finder", "icon": "folder", "color": "#854F0B",
                 "path": "/System/Library/CoreServices/Finder.app", "process": "Finder"}
    else:
        term = {"type": "app", "name": "Terminal", "icon": "term", "color": "#444441",
                "path": "/usr/bin/xterm", "process": "xterm"}
        files = {"type": "url", "name": "Files", "icon": "folder", "color": "#854F0B",
                 "url": "https://example.com/"}
    actions: dict[str, Any] = {
        "browser": {"type": "url", "name": "Browser", "icon": "globe", "color": "#185FA5",
                    "url": "https://duckduckgo.com/"},
        "terminal": term,
        "files": files,
        "mic": {"type": "toggle", "kind": "mic", "name": "Mic", "icon": "mic", "color": "#A32D2D",
                "on_label": "Muted", "off_label": "Live"},
        "vpn": {"type": "toggle", "kind": "vpn", "name": "VPN", "icon": "shield", "color": "#0F6E56",
                "on_label": "Up", "off_label": "Down"},
        "play": {"type": "media", "cmd": "play_pause", "name": "Play/pause", "icon": "play",
                 "color": "#3B6D11"},
        "lock": {"type": "lock", "name": "Lock PC", "icon": "lock", "color": "#5F5E5A"},
        "shot": {"type": "screenshot", "name": "Screenshot", "icon": "cam", "color": "#993556",
                 "dir": DEFAULT_SHOT_DIR},
        "evidence": dict(EVIDENCE_DEFAULT),
        "engage": {"type": "macro", "name": "Engage", "icon": "bolt", "color": "#993C1D",
                   "steps": [{"set": "vpn", "value": True}, {"wait": 1500}, {"do": "terminal"},
                             {"do": "browser"}]},
        "wrap": {"type": "macro", "name": "Wrap up", "icon": "moon", "color": "#444441",
                 "steps": [{"close": "terminal"}, {"set": "vpn", "value": False}, {"do": "lock"}]},
    }
    return {
        "version": 1,
        "server": {
            "port": 8443,
            "require_pc_approval": True,
            "allow_shell_actions": False,
            "allow_phone_add_discovered_apps": True,
            "device_idle_expiry_days": 90,
            "trusted_networks": {"enabled": True, "subnets": [], "ssids": []},
        },
        "integrations": {
            "public_ip": {"enabled": True, "url": "https://ipinfo.io/json", "interval_s": 60},
            "weather": {"enabled": True, "lat": 14.5995, "lon": 120.9842, "label": "Manila"},
            "lhm_url": "http://127.0.0.1:8085/data.json",
            "macmon": True,
            "macos_request_location": True,
            "meetings": {"teams": True, "zoom": True},
        },
        "updates": {"enabled": True, "repo": "ldprldpr/loadout"},
        "vpn": {"interfaces": [], "expected_egress_cidrs": [], "up": [], "down": []},
        "actions": actions,
        "look": {"theme": "midnight", "ac": "#5DCAA5", "ks": "solid", "kr": 14, "grid": "5x2",
                 "side": "left", "w": {k: True for k in WIDGETS},
                 "tz": ["UTC", "Europe/London", "America/New_York"],
                 "awake": True, "dim": 2, "night": True},
        "pomodoro": dict(POMO_DEFAULT),
        "pages": [
            {"n": "Work", "slots": [{"k": k, "c": None} for k in
                                    ["browser", "terminal", "files", "mic", "play", "shot", "lock"]]},
            {"n": "Pentest", "slots": [{"k": k, "c": None} for k in
                                       ["engage", "vpn", "terminal", "browser", "evidence", "shot", "wrap", "mic"]]},
        ],
    }


# --------------------------------------------------------------------------- validation helpers

def _clean_text(v: Any, maxlen: int, field: str) -> str:
    if not isinstance(v, str):
        raise ConfigError(f"{field}: expected text")
    # Strip control / bidi-override characters; the client also renders as text only.
    v = "".join(ch for ch in v if ch.isprintable() and ch not in "\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069")
    v = v.strip()
    if not v or len(v) > maxlen:
        raise ConfigError(f"{field}: must be 1-{maxlen} characters")
    return v


def _argv(v: Any, field: str) -> list[str]:
    if not isinstance(v, list) or not v or len(v) > MAX_ARGV:
        raise ConfigError(f"{field}: must be a non-empty list of at most {MAX_ARGV} strings")
    out = []
    for a in v:
        if not isinstance(a, str) or len(a) > MAX_ARG_LEN or "\x00" in a:
            raise ConfigError(f"{field}: each argument must be a string without NUL bytes")
        out.append(a)
    return out


def _color(v: Any, field: str) -> str:
    if not isinstance(v, str) or not HEX_RE.match(v):
        raise ConfigError(f"{field}: colour must look like #1A2B3C")
    return v.upper()


def validate_action(aid: str, a: Any, all_ids: set[str]) -> dict[str, Any]:
    if not ID_RE.match(aid):
        raise ConfigError(f"action id {aid!r}: use lowercase letters, digits, - and _")
    if not isinstance(a, dict):
        raise ConfigError(f"action {aid}: must be an object")
    t = a.get("type")
    if t not in ACTION_TYPES:
        raise ConfigError(f"action {aid}: unknown type {t!r}")
    out: dict[str, Any] = {
        "type": t,
        "name": _clean_text(a.get("name", aid), 24, f"action {aid}.name"),
        "icon": a.get("icon") if a.get("icon") in ICONS else "app",
        "color": _color(a.get("color", "#444441"), f"action {aid}.color"),
        "confirm": bool(a.get("confirm", False)),
    }
    if t == "app":
        if "bundle_id" in a:
            out["bundle_id"] = _clean_text(a["bundle_id"], 128, f"action {aid}.bundle_id")
        else:
            p = a.get("path")
            if not isinstance(p, str) or not p or "\x00" in p:
                raise ConfigError(f"action {aid}: app needs an absolute 'path' or 'bundle_id'")
            if not (os.path.isabs(p) or re.match(r"^[A-Za-z]:\\", p)):
                raise ConfigError(f"action {aid}: path must be absolute")
            out["path"] = p
        out["args"] = _argv(a["args"], f"action {aid}.args") if a.get("args") else []
        if a.get("process"):
            out["process"] = _clean_text(a["process"], 128, f"action {aid}.process")
        out["discovered"] = bool(a.get("discovered", False))
    elif t == "url":
        u = a.get("url")
        if not isinstance(u, str) or not re.match(r"^https?://[^\s\"'<>\\]{1,2000}$", u):
            raise ConfigError(f"action {aid}: url must start with http:// or https://")
        out["url"] = u
    elif t == "hotkey":
        k = a.get("keys")
        if not isinstance(k, str) or not KEYS_RE.match(k.lower()):
            raise ConfigError(f"action {aid}: keys like 'ctrl+shift+m'")
        out["keys"] = k.lower()
    elif t == "media":
        if a.get("cmd") not in MEDIA_CMDS:
            raise ConfigError(f"action {aid}: cmd must be one of {sorted(MEDIA_CMDS)}")
        out["cmd"] = a["cmd"]
    elif t == "shell":
        out["argv"] = _argv(a.get("argv"), f"action {aid}.argv")
        to = a.get("timeout", 30)
        if not isinstance(to, (int, float)) or not 1 <= to <= 600:
            raise ConfigError(f"action {aid}: timeout 1-600 s")
        out["timeout"] = float(to)
        out["confirm"] = bool(a.get("confirm", True))  # shell defaults to confirm-on-PC
    elif t == "toggle":
        kind = a.get("kind")
        if kind not in TOGGLE_KINDS:
            raise ConfigError(f"action {aid}: toggle kind must be mic, vpn or custom")
        out["kind"] = kind
        out["on_label"] = _clean_text(a.get("on_label", "On"), 16, f"action {aid}.on_label")
        out["off_label"] = _clean_text(a.get("off_label", "Off"), 16, f"action {aid}.off_label")
        if kind == "custom":
            out["on"] = _argv(a.get("on"), f"action {aid}.on")
            out["off"] = _argv(a.get("off"), f"action {aid}.off")
            out["status"] = _argv(a.get("status"), f"action {aid}.status")
    elif t in ("screenshot", "evidence"):
        d = a.get("dir", DEFAULT_SHOT_DIR)
        if not isinstance(d, str) or not d or "\x00" in d or len(d) > 512:
            raise ConfigError(f"action {aid}: dir must be a path")
        out["dir"] = DEFAULT_SHOT_DIR if d == LEGACY_SHOT_DIR else d  # migrate the old default
    elif t == "macro":
        steps = a.get("steps")
        if not isinstance(steps, list) or not 1 <= len(steps) <= MAX_MACRO_STEPS:
            raise ConfigError(f"action {aid}: 1-{MAX_MACRO_STEPS} steps")
        clean = []
        for i, st in enumerate(steps):
            if not isinstance(st, dict) or len(st) not in (1, 2):
                raise ConfigError(f"action {aid} step {i + 1}: invalid")
            if "wait" in st:
                w = st["wait"]
                if not isinstance(w, int) or not 0 <= w <= MAX_WAIT_MS:
                    raise ConfigError(f"action {aid} step {i + 1}: wait 0-{MAX_WAIT_MS} ms")
                clean.append({"wait": w})
            elif "do" in st or "close" in st:
                key = "do" if "do" in st else "close"
                ref = st[key]
                if ref not in all_ids or ref == aid:
                    raise ConfigError(f"action {aid} step {i + 1}: unknown action {ref!r}")
                clean.append({key: ref})
            elif "set" in st:
                if st["set"] not in all_ids or not isinstance(st.get("value"), bool):
                    raise ConfigError(f"action {aid} step {i + 1}: set needs a toggle id and true/false")
                clean.append({"set": st["set"], "value": st["value"]})
            else:
                raise ConfigError(f"action {aid} step {i + 1}: use do, close, set or wait")
        out["steps"] = clean
    return out


POMO_DEFAULT = {"focus": 25, "short": 5, "long": 15, "rounds": 4, "auto": False}
POMO_RANGES = {"focus": (5, 120), "short": (1, 30), "long": (5, 60), "rounds": (2, 8)}


def validate_pomodoro(v: Any) -> dict[str, Any]:
    if v is None:
        return dict(POMO_DEFAULT)
    if not isinstance(v, dict):
        raise ConfigError("pomodoro: must be an object")
    out: dict[str, Any] = {}
    for k, (lo, hi) in POMO_RANGES.items():
        x = v.get(k, POMO_DEFAULT[k])
        if isinstance(x, bool) or not isinstance(x, int) or not lo <= x <= hi:
            raise ConfigError(f"pomodoro.{k}: whole number {lo}-{hi}")
        out[k] = x
    out["auto"] = bool(v.get("auto", False))
    return out


def validate_look(v: Any) -> dict[str, Any]:
    if not isinstance(v, dict):
        raise ConfigError("look: must be an object")
    d = default_config()["look"]
    out = {
        "theme": v.get("theme") if v.get("theme") in THEMES else d["theme"],
        "ac": v.get("ac").upper() if isinstance(v.get("ac"), str) and HEX_RE.match(v["ac"]) else d["ac"],
        "ks": v.get("ks") if v.get("ks") in KEY_STYLES else d["ks"],
        "kr": int(v["kr"]) if isinstance(v.get("kr"), (int, float)) and 4 <= v["kr"] <= 28 else d["kr"],
        "grid": v.get("grid") if v.get("grid") in GRIDS else d["grid"],
        "side": v.get("side") if v.get("side") in SIDES else d["side"],
    }
    w = v.get("w") if isinstance(v.get("w"), dict) else {}
    out["w"] = {k: bool(w.get(k, True)) for k in WIDGETS}
    tz = v.get("tz") if isinstance(v.get("tz"), list) else []
    out["awake"] = bool(v.get("awake", d["awake"]))
    out["dim"] = v["dim"] if v.get("dim") in DIM_MINUTES and not isinstance(v.get("dim"), bool) else d["dim"]
    out["night"] = bool(v.get("night", d["night"]))
    out["tz"] = [(z if isinstance(z, str) and len(z) <= 40 and TZ_RE.match(z) else "") for z in (tz + ["", "", ""])[:3]]
    return out


def validate_pages(v: Any, action_ids: set[str]) -> list[dict[str, Any]]:
    if not isinstance(v, list) or not 1 <= len(v) <= MAX_PAGES:
        raise ConfigError(f"pages: 1-{MAX_PAGES} pages")
    out = []
    for i, p in enumerate(v):
        if not isinstance(p, dict):
            raise ConfigError(f"page {i + 1}: invalid")
        name = _clean_text(p.get("n", f"Page {i + 1}"), 14, f"page {i + 1} name")
        slots = p.get("slots")
        if not isinstance(slots, list) or len(slots) > SLOTS_PER_PAGE:
            raise ConfigError(f"page {i + 1}: at most {SLOTS_PER_PAGE} keys")
        clean_slots = []
        for s in slots:
            if s is None:
                clean_slots.append(None)
                continue
            if not isinstance(s, dict) or s.get("k") not in action_ids:
                raise ConfigError(f"page {i + 1}: key refers to an unknown action")
            c = s.get("c")
            if c is not None:
                c = _color(c, f"page {i + 1} key colour")
            clean_slots.append({"k": s["k"], "c": c})
        out.append({"n": name, "slots": clean_slots})
    return out


def validate_config(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ConfigError("config.json must be a JSON object")
    base = default_config()
    cfg = copy.deepcopy(base)

    srv = raw.get("server", {})
    if not isinstance(srv, dict):
        raise ConfigError("server: must be an object")
    port = srv.get("port", 8443)
    if not isinstance(port, int) or not 1024 <= port <= 65535:
        raise ConfigError("server.port: 1024-65535")
    cfg["server"]["port"] = port
    for k in ("require_pc_approval", "allow_shell_actions", "allow_phone_add_discovered_apps"):
        if k in srv:
            cfg["server"][k] = bool(srv[k])
    exp = srv.get("device_idle_expiry_days", 90)
    if not isinstance(exp, int) or not 1 <= exp <= 3650:
        raise ConfigError("server.device_idle_expiry_days: 1-3650")
    cfg["server"]["device_idle_expiry_days"] = exp
    tn = srv.get("trusted_networks", {})
    if not isinstance(tn, dict):
        raise ConfigError("server.trusted_networks: must be an object")
    subnets = []
    for s in tn.get("subnets", []):
        try:
            net = ipaddress.ip_network(s, strict=False)
        except (ValueError, TypeError) as e:
            raise ConfigError(f"server.trusted_networks.subnets: {s!r} is not a network") from e
        if not net.is_private:
            raise ConfigError(f"server.trusted_networks.subnets: {s} is not a private range")
        subnets.append(str(net))
    ssids = [_clean_text(x, 64, "trusted ssid") for x in tn.get("ssids", [])]
    cfg["server"]["trusted_networks"] = {"enabled": bool(tn.get("enabled", True)),
                                         "subnets": subnets, "ssids": ssids}

    integ = raw.get("integrations", {})
    if isinstance(integ, dict):
        pi = integ.get("public_ip", {})
        if isinstance(pi, dict):
            url = pi.get("url", base["integrations"]["public_ip"]["url"])
            if not isinstance(url, str) or not url.startswith("https://"):
                raise ConfigError("integrations.public_ip.url must be https://")
            iv = pi.get("interval_s", 60)
            cfg["integrations"]["public_ip"] = {"enabled": bool(pi.get("enabled", True)), "url": url,
                                                "interval_s": iv if isinstance(iv, int) and 15 <= iv <= 3600 else 60}
        we = integ.get("weather", {})
        if isinstance(we, dict):
            lat, lon = we.get("lat", 14.5995), we.get("lon", 120.9842)
            if not (isinstance(lat, (int, float)) and -90 <= lat <= 90 and isinstance(lon, (int, float)) and -180 <= lon <= 180):
                raise ConfigError("integrations.weather: lat/lon out of range")
            cfg["integrations"]["weather"] = {"enabled": bool(we.get("enabled", True)), "lat": float(lat), "lon": float(lon),
                                              "label": _clean_text(we.get("label", "Weather"), 24, "weather label")}
        lhm = integ.get("lhm_url", base["integrations"]["lhm_url"])
        if not isinstance(lhm, str) or not re.match(r"^http://(127\.0\.0\.1|localhost)(:\d{1,5})?/", lhm):
            raise ConfigError("integrations.lhm_url must point at 127.0.0.1 or localhost")
        cfg["integrations"]["lhm_url"] = lhm
        cfg["integrations"]["macmon"] = bool(integ.get("macmon", True))
        cfg["integrations"]["macos_request_location"] = bool(integ.get("macos_request_location", True))
        mt = integ.get("meetings", {})
        if isinstance(mt, dict):
            cfg["integrations"]["meetings"] = {"teams": bool(mt.get("teams", True)), "zoom": bool(mt.get("zoom", True))}

    up = raw.get("updates", {})
    if not isinstance(up, dict):
        raise ConfigError("updates: must be an object")
    repo = up.get("repo", base["updates"]["repo"])
    if not isinstance(repo, str) or not REPO_RE.match(repo):
        raise ConfigError("updates.repo: use owner/name")
    cfg["updates"] = {"enabled": bool(up.get("enabled", True)), "repo": repo}

    vpn = raw.get("vpn", {})
    if not isinstance(vpn, dict):
        raise ConfigError("vpn: must be an object")
    cidrs = []
    for c in vpn.get("expected_egress_cidrs", []):
        try:
            cidrs.append(str(ipaddress.ip_network(c, strict=False)))
        except (ValueError, TypeError) as e:
            raise ConfigError(f"vpn.expected_egress_cidrs: {c!r} invalid") from e
    cfg["vpn"] = {
        "interfaces": [_clean_text(x, 64, "vpn interface") for x in vpn.get("interfaces", [])],
        "expected_egress_cidrs": cidrs,
        "up": _argv(vpn["up"], "vpn.up") if vpn.get("up") else [],
        "down": _argv(vpn["down"], "vpn.down") if vpn.get("down") else [],
    }

    acts = raw.get("actions", base["actions"])
    if not isinstance(acts, dict) or not acts or len(acts) > 200:
        raise ConfigError("actions: 1-200 actions")
    if "actions" in raw and "evidence" not in acts and len(acts) < 200 and \
            not any(isinstance(a, dict) and a.get("type") == "evidence" for a in acts.values()):
        acts = {**acts, "evidence": dict(EVIDENCE_DEFAULT)}  # migration: older configs gain the key
    ids = set(acts)
    cfg["actions"] = {aid: validate_action(aid, a, ids) for aid, a in acts.items()}
    # Macros may only reference non-macro actions (no nesting / loops).
    for aid, a in cfg["actions"].items():
        if a["type"] == "macro":
            for st in a["steps"]:
                ref = st.get("do") or st.get("close") or st.get("set")
                if ref and cfg["actions"][ref]["type"] == "macro":
                    raise ConfigError(f"action {aid}: macros cannot run other macros")
                if "set" in st and cfg["actions"][ref]["type"] != "toggle":
                    raise ConfigError(f"action {aid}: 'set' must target a toggle")
                if "close" in st and cfg["actions"][ref]["type"] != "app":
                    raise ConfigError(f"action {aid}: 'close' must target an app")

    cfg["look"] = validate_look(raw.get("look", base["look"]))
    cfg["pomodoro"] = validate_pomodoro(raw.get("pomodoro"))
    cfg["pages"] = validate_pages(raw.get("pages", base["pages"]), ids)
    return cfg


# --------------------------------------------------------------------------- store

def _check_owner_and_mode(path: Path) -> None:
    """config.json decides which commands run: refuse it if someone else could have written it."""
    if os.name != "posix":
        return  # %APPDATA% is protected by the per-user profile ACL on Windows
    st = os.stat(path)
    if st.st_uid != os.getuid():
        raise ConfigError("config.json is owned by another user; refusing to load it")
    if st.st_mode & 0o022:
        raise ConfigError("config.json is writable by other users; run: chmod 600 config.json")
    if st.st_mode & 0o044:
        os.chmod(path, 0o600)  # tighten read access silently


class ConfigStore:
    """Thread-safe holder for the validated config, persisted to config.json."""

    def __init__(self, directory: Path | None = None) -> None:
        self.dir = directory or app_dir()
        self.path = self.dir / "config.json"
        self._lock = threading.RLock()
        self.error: str | None = None
        self.data = self._load()

    def _load(self) -> dict[str, Any]:
        if not self.path.exists():
            cfg = default_config()
            atomic_write(self.path, json.dumps(cfg, indent=2))
            return cfg
        try:
            _check_owner_and_mode(self.path)
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            self.error = None
            return validate_config(raw)
        except (OSError, json.JSONDecodeError, ConfigError) as e:
            # Fail closed: keep defaults but report; never execute half-parsed actions.
            self.error = f"config.json not loaded: {e}"
            return default_config()

    def reload(self) -> str | None:
        with self._lock:
            self.data = self._load()
            return self.error

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return copy.deepcopy(self.data)

    def update_layout(self, pages: Any, look: Any) -> dict[str, Any]:
        """Apply a phone-submitted layout. Raises ConfigError on anything invalid."""
        with self._lock:
            ids = set(self.data["actions"])
            new_pages = validate_pages(pages, ids)
            new_look = validate_look(look)
            self.data["pages"], self.data["look"] = new_pages, new_look
            self._save()
            return {"pages": copy.deepcopy(new_pages), "look": copy.deepcopy(new_look)}

    def update_pomodoro(self, v: Any) -> dict[str, Any]:
        with self._lock:
            self.data["pomodoro"] = validate_pomodoro(v)
            self._save()
            return dict(self.data["pomodoro"])

    def add_discovered_app(self, aid: str, name: str, path: str, process: str | None) -> None:
        with self._lock:
            if aid in self.data["actions"]:
                return
            if len(self.data["actions"]) >= 200:
                raise ConfigError("too many actions")
            a = {"type": "app", "name": name[:24] or "App", "icon": "app", "color": "#444441",
                 "path": path, "discovered": True}
            if process:
                a["process"] = process
            self.data["actions"][aid] = validate_action(aid, a, set(self.data["actions"]) | {aid})
            self._save()

    def set_trusted_network(self, subnet: str | None, ssid: str | None) -> None:
        with self._lock:
            tn = self.data["server"]["trusted_networks"]
            if subnet and subnet not in tn["subnets"]:
                tn["subnets"].append(subnet)
            if ssid and ssid not in tn["ssids"]:
                tn["ssids"].append(ssid)
            self._save()

    def _save(self) -> None:
        atomic_write(self.path, json.dumps(self.data, indent=2))
