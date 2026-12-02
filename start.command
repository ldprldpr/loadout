#!/bin/bash
# Loadout starter for macOS. Double-click to run.
# First run: sets up a private Python environment in .venv (a few minutes, needs internet once).
# Later runs: starts Loadout immediately.
set -u
cd "$(dirname "$0")" || exit 1

say_step() { printf "\n\033[1;33m▶ %s\033[0m\n" "$1"; }
fail() {
  printf "\n\033[1;31m✖ %s\033[0m\n" "$1"
  read -r -p "Press Return to close this window…" _
  exit 1
}

# 1. Find Python 3.11+.
PY=""
for c in python3.12 python3.13 python3.14 python3.11 python3 \
         /Library/Frameworks/Python.framework/Versions/Current/bin/python3 /opt/homebrew/bin/python3; do
  if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys; sys.exit(0 if sys.version_info >= (3,11) else 1)' 2>/dev/null; then
    PY="$c"; break
  fi
done
if [ -z "$PY" ]; then
  open "https://www.python.org/downloads/macos/"
  fail "Python 3.11 or newer is needed. Install it from the page that just opened, then double-click start.command again."
fi

# 2. Set up (or refresh) the environment when it's missing or the lock file changed.
LOCK="requirements/lock.txt"
STAMP=".venv/.loadout-installed"
WANT="$(shasum -a 256 "$LOCK" | cut -d' ' -f1) $("$PY" -c 'import sys; print(sys.version_info[:2])')"
if [ ! -x .venv/bin/python ] || [ "$(cat "$STAMP" 2>/dev/null)" != "$WANT" ]; then
  START=$(date +%s)
  say_step "First-time setup (only happens once, usually 2–5 minutes). Keep this window open."
  say_step "Step 1 of 3: creating Loadout's private Python environment…"
  rm -rf .venv
  "$PY" -m venv .venv || fail "Couldn't create the Python environment."
  .venv/bin/python -m pip install --quiet --disable-pip-version-check --upgrade pip >/dev/null 2>&1
  TOTAL=$(grep -cE '^[A-Za-z0-9_.-]+==' "$LOCK")
  say_step "Step 2 of 3: downloading and installing about $TOTAL packages (~150 MB). Progress shows below."
  echo "  (Lines starting with \"Ignoring\" are normal: those are the Windows-only parts.)"
  # --require-hashes: every package must match the hash in the lock file (protects against tampered downloads)
  if ! .venv/bin/python -m pip install --disable-pip-version-check --progress-bar on \
        --require-hashes --no-deps -r "$LOCK"; then
    fail "Install failed. Check your internet connection and try again. If it keeps failing, send the text above to Claude."
  fi
  echo "$WANT" > "$STAMP"
  say_step "Setup complete in $(( $(date +%s) - START )) seconds."
fi

# 3. Start Loadout in the background so this window can be closed.
if pgrep -f "loadout-app/run.py" >/dev/null 2>&1 || pgrep -f "$(pwd)/run.py" >/dev/null 2>&1; then
  say_step "Loadout is already running (look for it in the menu bar)."
else
  say_step "Step 3 of 3: starting Loadout…"
  nohup .venv/bin/python "$(pwd)/run.py" > .loadout-console.log 2>&1 &
  disown
  sleep 3
  if ! kill -0 $! 2>/dev/null; then
    cat .loadout-console.log
    fail "Loadout stopped right away. The message above says why."
  fi
  say_step "Loadout is running. Its window shows the link and pairing code for your phone."
fi
echo "You can close this Terminal window."
