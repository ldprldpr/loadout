"""Entry point: `python -m loadout` (GUI) or `python -m loadout --headless` (console, for servers/tests)."""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

from .config import app_dir


def _icon_path() -> str:
    base = getattr(sys, "_MEIPASS", None)
    root = Path(base) if base else Path(__file__).resolve().parent.parent
    for p in (root / "packaging" / "icons" / "loadout-256.png", root / "loadout" / "web" / "icon-512.png"):
        if p.exists():
            return str(p)
    return ""


def main() -> int:
    ap = argparse.ArgumentParser(prog="loadout")
    ap.add_argument("--headless", action="store_true", help="run without a window; approvals via this console")
    args = ap.parse_args()

    from .server import Controller

    if args.headless:
        ctl = Controller()
        ctl.start()
        try:
            last = ""
            while True:
                s = ctl.status()
                line = f"{'RUNNING' if s['running'] else 'STOPPED'} {s['url'] or ''} code={s['code']} {s['reason']}"
                if line != last:
                    print(line, flush=True)
                    last = line
                while not ctl.requests.empty():
                    req = ctl.requests.get_nowait()
                    ans = input(f"{req['text']} Allow? [y/N] ").strip().lower() == "y"
                    if req["kind"] == "pair":
                        ctl.pairing.decide(req["id"], ans)
                    else:
                        ctl.answer(req["id"], ans)
                time.sleep(1)
        except KeyboardInterrupt:
            ctl.shutdown()
        return 0

    from PySide6.QtCore import QLockFile

    lock = QLockFile(str(app_dir() / "loadout.lock"))
    if not lock.tryLock(100):
        print("Loadout is already running.", file=sys.stderr)
        return 1
    from .gui import run_gui

    ctl = Controller()
    ctl.start()
    return run_gui(ctl, _icon_path())


if __name__ == "__main__":
    sys.exit(main())
