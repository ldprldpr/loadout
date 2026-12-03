"""Real app icons for app keys: rendered once on the PC, cached as PNG, served to paired phones only."""
from __future__ import annotations

import asyncio
import hashlib
import re
from pathlib import Path
from typing import Any

from .config import atomic_write
from .platforms.base import Platform, expand

KEY_RE = re.compile(r"^[0-9a-f]{16}$")
MAX_ICON = 1024 * 1024
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


def icon_key(path: str) -> str:
    return hashlib.sha256(path.encode("utf-8", "surrogatepass")).hexdigest()[:16]


class IconCache:
    def __init__(self, directory: Path, plat: Platform) -> None:
        self.dir = directory / "icons"
        self.plat = plat
        self._failed: set[str] = set()
        self._lock = asyncio.Lock()

    def file(self, key: str) -> Path | None:
        if not KEY_RE.match(key or ""):
            return None
        p = self.dir / f"{key}.png"
        return p if p.is_file() else None

    def key_for(self, a: dict[str, Any]) -> str | None:
        if a.get("type") != "app" or not a.get("path"):
            return None
        k = icon_key(a["path"])
        return k if self.file(k) else None

    async def refresh(self, actions: dict[str, dict[str, Any]]) -> bool:
        """Render icons for app actions that don't have one yet. Returns True if any were added."""
        async with self._lock:
            want = {}
            for a in actions.values():
                p = a.get("path")
                if a.get("type") == "app" and p and not self.file(icon_key(p)) and p not in self._failed:
                    want[expand(p)] = p
            if not want:
                return False
            try:
                got = await asyncio.to_thread(self.plat.app_icons, list(want), 128)
            except Exception:  # noqa: BLE001 - icons are cosmetic
                got = {}
            added = False
            for real, orig in want.items():
                data = got.get(real)
                if isinstance(data, (bytes, bytearray)) and 0 < len(data) <= MAX_ICON and data.startswith(PNG_MAGIC):
                    atomic_write(self.dir / f"{icon_key(orig)}.png", bytes(data), mode=0o600)
                    added = True
                else:
                    self._failed.add(orig)  # retried after a restart, not every cycle
            return added
