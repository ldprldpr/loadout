from __future__ import annotations

import sys

from .base import Platform


def get_platform() -> Platform:
    if sys.platform == "win32":
        from .windows import WindowsPlatform
        return WindowsPlatform()
    if sys.platform == "darwin":
        from .macos import MacPlatform
        return MacPlatform()
    return Platform()  # generic: used for tests on Linux
