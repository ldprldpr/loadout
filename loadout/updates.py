"""Update notifier: compares this build with the latest GitHub Release and downloads + verifies the new zip.

Never installs anything by itself: it downloads the zip for this OS to ~/Downloads, checks its SHA-256 against
the release's SHA256SUMS file, and shows it. HTTPS only, GitHub hosts only (redirects included), size-capped.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import urllib.request
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

API = "https://api.github.com/repos/{repo}/releases/latest"
HOSTS = {"api.github.com", "github.com", "objects.githubusercontent.com", "release-assets.githubusercontent.com"}
MAX_JSON = 1024 * 1024
MAX_ZIP = 400 * 1024 * 1024
TIMEOUT = 15
SHA_LINE = re.compile(r"^([0-9a-f]{64})\s+\*?([A-Za-z0-9._-]{1,100})$")
NAME_RE = re.compile(r"^[A-Za-z0-9._-]{1,100}$")


class UpdateError(Exception):
    pass


def asset_name() -> str:
    return "Loadout-macos.zip" if sys.platform == "darwin" else "Loadout-windows.zip"


def parse_version(v: Any) -> tuple[int, ...] | None:
    m = re.fullmatch(r"v?(\d{1,6}(?:\.\d{1,6}){0,3})", str(v or "").strip())
    return tuple(int(x) for x in m.group(1).split(".")) if m else None


def newer(latest: str, current: str) -> bool:
    a, b = parse_version(latest), parse_version(current)
    return bool(a and b and a > b)


def _check_url(url: str) -> None:
    u = urlsplit(url)
    if u.scheme != "https" or u.hostname not in HOSTS or u.port not in (None, 443):
        raise UpdateError(f"refusing to contact {u.hostname or url!r}")


class _GitHubOnly(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[no-untyped-def]
        _check_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _open(url: str, accept: str) -> Any:
    _check_url(url)
    opener = urllib.request.build_opener(_GitHubOnly)
    req = urllib.request.Request(url, headers={"Accept": accept, "User-Agent": "Loadout-updater"})
    return opener.open(req, timeout=TIMEOUT)  # nosec B310 - https + GitHub host allowlist enforced above


def check(repo: str, current: str) -> dict[str, Any] | None:
    """Return info about a newer release for this OS, or None when up to date."""
    with _open(API.format(repo=repo), "application/vnd.github+json") as r:
        d = json.loads(r.read(MAX_JSON + 1)[:MAX_JSON])
    if not isinstance(d, dict) or d.get("draft") or d.get("prerelease"):
        return None
    tag = str(d.get("tag_name", ""))
    if not newer(tag, current):
        return None
    want = asset_name()
    assets = {a.get("name"): a for a in d.get("assets", []) if isinstance(a, dict)}
    zip_a, sums_a = assets.get(want), assets.get("SHA256SUMS")
    if not zip_a or not sums_a:
        return None
    page = str(d.get("html_url", ""))
    return {"version": tag[:32], "page": page if page.startswith(f"https://github.com/{repo}/") else "",
            "zip": str(zip_a.get("browser_download_url", "")), "sums": str(sums_a.get("browser_download_url", "")),
            "name": want, "size": int(zip_a.get("size") or 0)}


def _expected_sha(info: dict[str, Any]) -> str:
    with _open(info["sums"], "application/octet-stream") as r:
        text = r.read(64 * 1024).decode("utf-8", "replace")
    for line in text.splitlines():
        m = SHA_LINE.match(line.strip())
        if m and m.group(2) == info["name"]:
            return m.group(1)
    raise UpdateError("this build is not listed in SHA256SUMS")


def download(info: dict[str, Any], dest: Path | None = None) -> Path:
    """Download the zip to ~/Downloads, verify SHA-256, return its path. Never runs it."""
    if not NAME_RE.match(info.get("name", "")):
        raise UpdateError("bad asset name")
    if info.get("size", 0) > MAX_ZIP:
        raise UpdateError("update is unexpectedly large")
    expected = _expected_sha(info)
    dest = dest or Path.home() / "Downloads"
    dest.mkdir(parents=True, exist_ok=True)
    stem = f"{info['name'][:-4]}-{re.sub(r'[^0-9A-Za-z.]', '', info['version'])}"
    final = dest / f"{stem}.zip"
    n = 2
    while final.exists():
        final, n = dest / f"{stem} ({n}).zip", n + 1
    part = final.with_suffix(".zip.part")
    h, total = hashlib.sha256(), 0
    try:
        with _open(info["zip"], "application/octet-stream") as r, open(part, "xb") as fh:
            while chunk := r.read(1024 * 1024):
                total += len(chunk)
                if total > MAX_ZIP:
                    raise UpdateError("update is unexpectedly large")
                h.update(chunk)
                fh.write(chunk)
        if h.hexdigest() != expected:
            raise UpdateError("SHA-256 mismatch: download discarded")
        os.replace(part, final)
    finally:
        if part.exists():
            part.unlink()
    return final
