# -*- mode: python ; coding: utf-8 -*-
# Build: pyinstaller --noconfirm --clean packaging/loadout.spec
# Always onedir (not onefile): avoids the Windows onefile temp-dir extraction class of issues.
import os
import sys

from PyInstaller.utils.hooks import collect_submodules

ROOT = os.path.abspath(os.path.join(SPECPATH, ".."))
ICONS = os.path.join(SPECPATH, "icons")

datas = [
    (os.path.join(ROOT, "loadout", "web"), os.path.join("loadout", "web")),
    (os.path.join(ICONS, "loadout-256.png"), os.path.join("packaging", "icons")),
]
hidden = ["qrcode.image.pil"]
if sys.platform == "win32":
    hidden += collect_submodules("winrt") + ["pycaw.pycaw", "comtypes.stream",
                                             "pynput.keyboard._win32", "pynput.mouse._win32"]
elif sys.platform == "darwin":
    hidden += ["pynput.keyboard._darwin", "pynput.mouse._darwin", "CoreWLAN", "CoreLocation"]

a = Analysis(
    [os.path.join(SPECPATH, "launch.py")],
    pathex=[ROOT],
    datas=datas,
    hiddenimports=hidden,
    excludes=["tkinter", "pytest", "PySide6.QtWebEngineCore", "PySide6.Qt3DCore"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, [],
    exclude_binaries=True,
    name="Loadout",
    console=False,
    icon=os.path.join(ICONS, "loadout.ico" if sys.platform == "win32" else "loadout.icns"),
    codesign_identity=os.environ.get("LOADOUT_CODESIGN_ID") or None,
)
coll = COLLECT(exe, a.binaries, a.datas, name="Loadout")

if sys.platform == "darwin":
    app = BUNDLE(
        coll,
        name="Loadout.app",
        icon=os.path.join(ICONS, "loadout.icns"),
        bundle_identifier="app.loadout.deck",
        info_plist={
            "CFBundleName": "Loadout",
            "CFBundleDisplayName": "Loadout",
            "CFBundleShortVersionString": "1.0.0",
            "NSHighResolutionCapable": True,
            "LSMinimumSystemVersion": "13.0",
            "NSLocationWhenInUseUsageDescription": "Loadout shows your Wi-Fi network name on your phone and uses it to "
                                                  "only run on networks you trust. macOS requires Location access to read it.",
            "NSLocationUsageDescription": "Loadout reads your Wi-Fi network name to check it is a trusted network.",
            "NSAppleEventsUsageDescription": "Loadout reads what Spotify is playing and controls the microphone input level.",
            "NSLocalNetworkUsageDescription": "Loadout lets your phone on the same Wi-Fi control this Mac.",
        },
    )
