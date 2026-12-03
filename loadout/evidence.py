"""Evidence capture: full-screen screenshot + a Markdown sidecar with context for the report.

The phone supplies only an optional note (plain text). Folder comes from config.json on the PC, filenames are
generated here, and the note is fenced so a Markdown viewer never renders it as links, images or HTML.
"""
from __future__ import annotations

import hashlib
import platform as _pf
import re
import socket
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .platforms.base import Platform, expand

MAX_NOTE = 2000
_BIDI = "\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069"


def clean_note(v: Any) -> str:
    if not isinstance(v, str):
        return ""
    v = v.replace("\r\n", "\n").replace("\r", "\n")
    v = "".join(ch for ch in v if (ch == "\n" or ch == "\t" or ch.isprintable()) and ch not in _BIDI)
    return v.strip()[:MAX_NOTE]


def _fence(text: str) -> str:
    longest = max((len(m) for m in re.findall(r"`+", text)), default=0)
    f = "`" * max(3, longest + 1)
    return f"{f}text\n{text}\n{f}"


def _stamp_name(d: Path, stem: str) -> Path:
    base = f"{stem}-{time.strftime('%Y%m%d-%H%M%S')}"
    for i in range(1, 100):
        p = d / (f"{base}.png" if i == 1 else f"{base}-{i}.png")
        if not p.exists() and not p.with_suffix(".md").exists():
            return p
    raise OSError("too many captures this second")


def capture(plat: Platform, directory: str, note: str, ctx: dict[str, Any], device: str) -> tuple[str, str]:
    d = Path(expand(directory))
    d.mkdir(parents=True, exist_ok=True)
    target = _stamp_name(d, "evidence")
    png = Path(plat.screenshot(str(d), name=target.name))
    digest = hashlib.sha256(png.read_bytes()).hexdigest()
    now = datetime.now().astimezone()
    net = ctx.get("net") or {}
    rows = [
        ("Captured (local)", now.strftime("%Y-%m-%d %H:%M:%S %Z (UTC%z)")),
        ("Captured (UTC)", now.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")),
        ("Host", socket.gethostname()),
        ("OS", f"{_pf.system()} {_pf.release()}"),
        ("Operator device", device),
        ("Public IP", " · ".join(str(x) for x in (net.get("ip"), net.get("cc"), net.get("org")) if x) or "unknown"),
        ("VPN", (f"up ({net.get('vpn_if')})" if net.get("vpn_if") else "up") if net.get("vpn") else "down"),
        ("LAN IP", ctx.get("lan_ip") or "unknown"),
        ("Wi-Fi", net.get("ssid") or "unknown"),
        ("Screenshot", png.name),
        ("SHA-256", digest),
    ]
    md = ["# Evidence " + png.stem, "", "| Field | Value |", "|---|---|"]
    md += [f"| {k} | {str(v).replace('|', '/').replace(chr(10), ' ')} |" for k, v in rows]
    md += ["", f"![{png.stem}]({png.name})", ""]
    if note:
        md += ["## Note", "", _fence(note), ""]
    side = png.with_suffix(".md")
    with open(side, "x", encoding="utf-8") as fh:  # "x": never overwrite an existing file
        fh.write("\n".join(md))
    return str(png), str(side)
