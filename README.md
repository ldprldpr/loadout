# Loadout

A personal stream deck: a landscape phone dashboard that launches apps, runs multi-step keys and shows your PC's status (Wi-Fi, public IP / VPN, temperatures, world clock, now playing). Runs on **Windows 10/11** and **macOS 13+**. The phone needs nothing installed: it's a web app served by your PC over HTTPS.

```
phone (browser / home-screen app)  ──wss + TLS (local CA)──▶  Loadout on your PC  ──▶  apps, media, mic, VPN …
```

## 1. Start it

You need Python 3.11 or newer ([python.org](https://www.python.org/downloads/)). Then double-click:

| macOS | Windows |
|---|---|
| **`start.command`** (the first time: right-click → *Open* → *Open*, because it was downloaded) | **`start.bat`** |

The **first** double-click sets up a private environment in `.venv` (a few minutes, needs internet once). After that it starts in seconds. Nothing is installed system-wide. Packages are checked against the hashes in `requirements/lock.txt`, so a tampered download fails the install.

Prefer a terminal? `python3 run.py` after the first-time setup, using `.venv/bin/python run.py` (macOS) or `.venv\Scripts\python run.py` (Windows). Add `--headless` to get the link and pairing code in the terminal instead of a window.

*Optional standalone app (no Python needed):* `./packaging/build_macos.sh` or `packaging\build_windows.ps1` builds `Loadout.app` / `Loadout.exe` with PyInstaller. GitHub Actions (`.github/workflows/build.yml`) also builds both on real Mac and Windows machines.

**First launch**
- **Windows:** SmartScreen may warn because the exe is unsigned: *More info → Run anyway*. When the firewall asks, allow **Private networks only**.
- **macOS:** right-click the app → *Open* the first time (unsigned). Grant what you use under *System Settings → Privacy & Security*:

| Permission | Needed for |
|---|---|
| Accessibility | hotkeys, media keys, Lock PC |
| Screen Recording | Screenshot key |
| Automation → Spotify | now playing fallback |
| Location Services | showing the Wi-Fi name, trusted-network check by SSID |
| Local Network | phone connections (macOS 15+) |

## 2. Pair your phone (once)

1. In the Loadout window, click **Trust this network** (Loadout never auto-trusts a network, so it stays off on hotel or client Wi-Fi).
2. Scan the QR code on the phone, then tap **Install the Loadout certificate**.
   - **iPhone:** Settings → General → VPN & Device Management → install the profile, then Settings → General → About → Certificate Trust Settings → turn on *Loadout Local CA*.
   - **Android:** Settings → Security → Encryption & credentials → Install a certificate → CA certificate.
   - Compare the fingerprint on the phone with the one in the PC window.
3. Reload the page, enter the 6-digit code from the PC window, and click **Allow** on the PC.
4. Add it to the home screen (Share → Add to Home Screen) for a fullscreen landscape app.

The certificate authority only works for private IP addresses and `.local` names (an X.509 name constraint), so it can't be used to impersonate public websites, even if its key leaks.

## 3. Configure keys: `config.json`

Use **Open config folder** in the PC window, edit `config.json`, then **Reload config**. The phone can rearrange keys, pages, colors and widgets, but it **can never create or edit commands**. Those exist only in this file.

```jsonc
"actions": {
  "burp":    { "type": "app", "name": "Burp Suite", "icon": "bug", "color": "#D85A30",
               "path": "C:\\Program Files\\BurpSuitePro\\BurpSuitePro.exe", "process": "BurpSuitePro.exe" },
  "burpmac": { "type": "app", "name": "Burp Suite", "icon": "bug", "path": "/Applications/Burp Suite Professional.app" },
  "scope":   { "type": "url", "name": "Scope doc", "icon": "note", "url": "https://notion.so/..." },
  "mute":    { "type": "toggle", "kind": "mic", "name": "Mic", "icon": "mic", "on_label": "Muted", "off_label": "Live" },
  "vpn":     { "type": "toggle", "kind": "vpn", "name": "VPN", "icon": "shield", "on_label": "Up", "off_label": "Down" },
  "snip":    { "type": "screenshot", "name": "Evidence", "icon": "cam", "dir": "~/Engagements/current/evidence" },
  "obsrec":  { "type": "hotkey", "name": "Record", "icon": "video", "keys": "ctrl+shift+r" },
  "nmap":    { "type": "shell", "name": "Quick scan", "icon": "net", "confirm": true, "timeout": 300,
               "argv": ["/opt/homebrew/bin/nmap", "-sV", "-T4", "-oA", "/Users/me/scans/quick", "10.10.10.0/24"] },
  "engage":  { "type": "macro", "name": "Engage", "icon": "bolt",
               "steps": [{ "set": "vpn", "value": true }, { "wait": 1500 }, { "do": "burp" }, { "do": "scope" }] }
}
```

| Type | Fields | Notes |
|---|---|---|
| `app` | `path` (absolute) or `bundle_id` (macOS), `args`, `process` | `process` enables the green "running" dot |
| `url` | `url` (http/https only) | |
| `hotkey` | `keys` like `ctrl+shift+m`, `cmd+space` | |
| `media` | `cmd`: `play_pause`, `next`, `previous`, `volume_up`, `volume_down`, `mute` | |
| `toggle` | `kind`: `mic`, `vpn`, or `custom` (+ `on`, `off`, `status` argv) | `status` exit code 0 = on |
| `screenshot` | `dir` | |
| `lock` | – | |
| `shell` | `argv` (list, never a string), `timeout`, `confirm` | **off by default**: set `server.allow_shell_actions: true`. Always asks on the PC unless `"confirm": false` |
| `macro` | `steps`: `do`, `close`, `set` + `value`, `wait` (ms) | max 20 steps, 30 s per wait, macros can't call macros |

Any key can take `"confirm": true`, which pops an Allow/Deny prompt on the PC (it defaults to Deny and auto-denies after 30 s).

**VPN toggle and leak check**

```jsonc
"vpn": {
  "interfaces": [],                                // optional: leave empty to auto-detect any active VPN tunnel
  "expected_egress_cidrs": ["185.65.134.0/24"],    // your VPN exit range: "VPN up" only if the public IP is inside it
  "up":   ["C:\\Windows\\System32\\schtasks.exe", "/run", "/tn", "Loadout-WG-Up"],
  "down": ["C:\\Windows\\System32\\schtasks.exe", "/run", "/tn", "Loadout-WG-Down"]
}
```

If the tunnel interface is up but the public IP is outside `expected_egress_cidrs`, the badge shows **Leak?** in red.

- **Windows:** WireGuard tunnel commands need admin rights. Create two scheduled tasks once, as admin, that run `wireguard.exe /installtunnelservice …` and `/uninstalltunnelservice …`. Loadout then only *triggers* them and never needs admin itself.
- **macOS:** `["/usr/sbin/scutil", "--nc", "start", "My VPN"]` works for VPNs that macOS manages, such as the WireGuard app.

**Temperatures**
- **Windows:** install [LibreHardwareMonitor](https://github.com/LibreHardwareMonitor/LibreHardwareMonitor) → Options → Remote Web Server → bind to **127.0.0.1**, port 8085 → Run. Don't bind it to 0.0.0.0: that exposes your sensors to the whole LAN without authentication.
- **macOS:** `brew install macmon` (no sudo needed).

**Pomodoro:** `"pomodoro": {"focus": 25, "short": 5, "long": 15, "rounds": 4, "auto": false}`, also editable from the phone (Customize → Pomodoro). The timer runs on the PC, so it keeps time while your phone is locked and all phones show the same timer.

**Other settings:** `server.port` (default 8443), `server.require_pc_approval` (keep `true`), `server.device_idle_expiry_days` (90), `server.trusted_networks`, `integrations.public_ip` (ipinfo.io by default, can be turned off), `integrations.weather` (Open-Meteo, set `lat`/`lon`).

## 4. Day to day

- **Pause:** keys stop working but phones stay connected. **Stop server** closes the port.
- **Revoke** a phone in the PC window: its session closes immediately.
- Closing the window keeps Loadout in the tray or menu bar. **Quit** is in the tray menu.
- `audit.log` in the config folder records pairings, key presses and revocations. It never records tokens.

## 5. Troubleshooting

| Symptom | Fix |
|---|---|
| Phone stuck on "Connecting…" | Update to the latest build: it switches to compatibility mode automatically. On iPhone, also check *Settings → General → About → Certificate Trust Settings → Loadout Local CA* is on |
| "Can't reach your PC" | The PC window must say **Running**; the phone must be on the same Wi‑Fi (not mobile data or a guest network); Mac firewall → allow Loadout |
| Works in Safari, not from the home screen | Home-screen apps need the certificate fully trusted (see above) and keep their own login, so pair once more inside it |
| Wrong address after connecting a VPN or second network | Loadout ignores VPN tunnels and stays on your trusted Wi‑Fi. Click **Stop → Start server** if you changed networks |

## 6. Security

See [`SECURITY_REVIEW.md`](SECURITY_REVIEW.md) for the threat model, findings and verified controls. To re-run the checks:

```bash
pip install --require-hashes --no-deps -r requirements/linux-dev.txt   # or requirements/lock.txt + pytest
python -m pytest -q tests          # 82 live attack/regression tests
bandit -q -r loadout -ll
```
