"""Append-only JSON-lines audit log with rotation. Never records tokens or command output."""
from __future__ import annotations

import json
import logging
import os
import logging.handlers
import time
from pathlib import Path
from typing import Any


class Audit:
    def __init__(self, directory: Path) -> None:
        self.path = directory / "audit.log"
        self.log = logging.getLogger("loadout.audit")
        self.log.setLevel(logging.INFO)
        self.log.propagate = False
        if not self.log.handlers:
            h = logging.handlers.RotatingFileHandler(self.path, maxBytes=2_000_000, backupCount=3, encoding="utf-8")
            h.setFormatter(logging.Formatter("%(message)s"))
            self.log.addHandler(h)
            if os.name == "posix":
                os.chmod(self.path, 0o600)  # device names, IPs and actions: owner-only
        self.recent: list[dict[str, Any]] = []

    def event(self, kind: str, **fields: Any) -> None:
        rec = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "event": kind}
        for k, v in fields.items():
            rec[k] = v if isinstance(v, (int, float, bool)) or v is None else str(v)[:200]
        self.log.info(json.dumps(rec, ensure_ascii=False))
        self.recent.append(rec)
        del self.recent[:-200]
