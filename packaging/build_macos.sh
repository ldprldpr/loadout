#!/usr/bin/env bash
# Build Loadout.app for macOS (run from the repo root; Python 3.12 from python.org or Homebrew).
set -euo pipefail
python3.12 -m venv .venv
./.venv/bin/python -m pip install --upgrade pip
# --require-hashes: refuse any package whose hash doesn't match the lock file (supply-chain check)
./.venv/bin/python -m pip install --require-hashes --no-deps -r requirements/lock.txt
./.venv/bin/pyinstaller --noconfirm --clean packaging/loadout.spec
# Ad-hoc signature (required to run on Apple Silicon). Set LOADOUT_CODESIGN_ID to sign with a Developer ID.
codesign --force --deep --sign "${LOADOUT_CODESIGN_ID:--}" dist/Loadout.app
ditto -c -k --keepParent dist/Loadout.app dist/Loadout-macos.zip
echo "Built dist/Loadout.app (zip: dist/Loadout-macos.zip)"
