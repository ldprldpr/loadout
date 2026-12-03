# Loadout v1.0: Security Review (pre-build)

| | |
|---|---|
| **Target** | Loadout v1.0: Python/aiohttp HTTPS+WebSocket server, PySide6 PC window, browser client |
| **Platforms** | Windows 10/11, macOS 13+ (tested on Linux with a recording fake platform) |
| **Date** | 2 December 2026 |
| **Method** | White-box: threat modelling, manual line-by-line review, SAST, SCA, live exploitation tests |
| **Result** | 2 Medium, 6 Low, 3 Informational: **all fixed and covered by regression tests**. 10 residual risks accepted and documented (§6). |

## 1. Executive summary

Loadout lets a phone on the LAN trigger actions on the PC, so in effect it is a **remote code execution service limited to a fixed set of actions**. The design keeps that set fixed and small:

- **The phone can only send action IDs.** Commands, paths and arguments exist only in `config.json` on the PC. Phone-submitted layout changes are checked against the existing action IDs, and attempts to inject commands through any message were refused (§5).
- **Trust is built in layers.** HTTPS uses a per-install certificate authority restricted to private IP addresses and `.local` names. Pairing uses a single-use 6-digit code plus an Allow click on the PC. Each phone gets a 256-bit token in an `HttpOnly`, `__Host-`, `SameSite=Strict` cookie, and only its hash is stored on disk.
- **Browser attacks are blocked at the edge.** The Host header is allowlisted (stops DNS rebinding). WebSocket connections must come from the PC's own Origin (stops cross-site WebSocket hijacking). API calls must carry a custom header and the correct Origin (stops CSRF). Clients must be on the LAN subnet.

The review found **no Critical or High issues**. The two Medium findings were an *insecure default* (the first network Loadout started on was trusted automatically) and *session revocation that didn't fully cut off a revoked device* (it kept receiving live status). Both are fixed.

## 2. Scope and threat model

| Adversary | Position | Goal |
|---|---|---|
| A1 LAN attacker | Same Wi-Fi (hotel, café, client site, compromised IoT device) | Pair a device, run actions, read status, cause denial of service |
| A2 Malicious website | Open in the phone's or PC's browser | CSRF, cross-site WebSocket hijacking, DNS rebinding, clickjacking |
| A3 Malicious content | Media titles (any YouTube video), file names of discovered apps | Stored XSS → run actions through the victim's session |
| A4 Local low-privilege user / malware | Same PC, different user, or the same user | Tamper with config or keys, hijack the binary |
| A5 Upstream supply chain | PyPI packages, GitHub Actions, the public IP / weather APIs | Malicious dependency, oversized or malformed responses |
| A6 Physical | Unlocked phone left unattended | Use the deck |

Out of scope: a fully compromised PC account (it already controls `config.json`), and OS-level vulnerabilities.

## 3. Methodology and tooling

| Stage | Tooling / approach | Result |
|---|---|---|
| SAST (Python) | `bandit 1.9.4`, all plugins | 1 Medium (false positive, B104), 9 Low (intentional broad `except` blocks in telemetry loops). Gate is clean at `-ll` |
| SAST (multi-language) | Semgrep with **735 community rules** (python, javascript, generic/secrets) | 76 hits, all triaged (§7). No real findings remained after the manual fixes |
| SCA | `pip-audit` against the hash-locked universal lock (Python 3.11–3.14, Windows + macOS) | No known vulnerabilities. A Python 3.10 branch would have pulled Pillow 12.3.0 (two 2026 CVEs, fixed in 13.0.0), so the minimum is now Python 3.11 with `Pillow>=13` |
| Advisory sweep | Manual check of 2025–2026 aiohttp and PyInstaller advisories | Minimum versions raised. Regression tests added for duplicate Host and absolute-form request targets |
| DAST | 101 pytest attacks and regressions against a live TLS server (§5), plus headless Chromium for XSS, the transport fallback and the Pomodoro UI | 101/101 pass |
| Manual | Line-by-line review of server, security, actions, platform code, client JS and GUI | Findings LO-01 … LO-11 |
| Build | Real PyInstaller build. The frozen binary refused to bind without a private LAN IP | Spec validated |

## 4. Findings

Severity follows CVSS v3.1 qualitative ratings in the LAN context. Mappings: OWASP Top 10:2025, OWASP API Security Top 10:2023, MITRE ATT&CK.

| ID | Severity | Title | OWASP | ATT&CK | Status |
|---|---|---|---|---|---|
| LO-01 | **Medium** | First run auto-trusted whatever network the PC was on | A02:2025, API8:2023 | T1110 (pairing brute force exposure), T1021 | Fixed |
| LO-02 | **Medium** | A revoked device could keep receiving live state | A07:2025, API2:2023 | T1078 | Fixed |
| LO-03 | Low | `config.json` ownership and permissions not enforced | A08:2025 | T1546 | Fixed |
| LO-04 | Low | No limit on WebSocket connections per device | API4:2023 | T1499.003 | Fixed |
| LO-05 | Low | Deeply nested JSON caused an unhandled `RecursionError` | A10:2025 | T1499.003 | Fixed |
| LO-06 | Low | Unbounded response bodies and followed redirects from third-party APIs | API10:2023 | T1499 | Fixed |
| LO-07 | Low | Qt auto-detected rich text in approval dialogs (prompt spoofing) | A05:2025 | T1656 | Fixed |
| LO-08 | Low | A macro's `close` step could terminate Loadout itself | A10:2025 | – | Fixed |
| LO-09 | Info | LibreHardwareMonitor reader followed HTTP redirects | API10:2023 | – | Fixed |
| LO-10 | Info | Dependency minimums allowed aiohttp versions affected by 2026 CVEs | A03:2025 | T1195.001 | Fixed |
| LO-11 | Info | `audit.log` created with default permissions (`0644`) | A02:2025 | – | Fixed |

---

### LO-01: First run auto-trusted the current network (Medium)

**Technical summary.** `Controller._trusted()` treated an empty `trusted_networks.subnets` list as a cue to add the current subnet and SSID automatically. If Loadout was first launched on hotel, café or client Wi-Fi, that network became permanently "trusted" and the HTTPS listener started there.

**PoC.**
1. Fresh install, PC joined to `Hotel-Guest` (`192.168.0.0/24`).
2. Launch Loadout: `config.json` now holds `"subnets": ["192.168.0.0/24"], "ssids": ["Hotel-Guest"]` and the server listens on `https://192.168.0.x:8443`.
3. From another guest device: `curl -k https://192.168.0.x:8443/api/session -H 'X-Loadout: 1'` → `200`. The pairing endpoint is now reachable, so per-IP and global lockouts are the only thing slowing a brute-force attempt.

**Impact.** *Technical:* the control service and its pairing endpoint are exposed on hostile networks; a social-engineering attempt on the Allow dialog becomes possible. *Business:* on an engagement, the tester's workstation advertises a remote-control service on the client's network: an OPSEC and contractual risk.

**Remediation (applied).** Loadout never auto-trusts. An empty trust list keeps the server **off** with the reason "New network: click Trust this network". Trust is an explicit click on the PC and is written to the audit log. *Defense in depth:* the listener binds only to the LAN interface IP (never `0.0.0.0`), and the client must be inside the bound subnet.
**Regression test:** `test_first_run_requires_explicit_trust`.

---

### LO-02: A revoked device could keep receiving live state (Medium)

**Technical summary.** Revocation scheduled the socket "kick" with `asyncio.ensure_future(...)` and kept no reference to it. Key presses were also launched with `create_task` without a reference. asyncio holds only weak references to tasks, so they can be garbage-collected before finishing. In addition, `_send_all()` broadcast state to every open socket without re-checking that the device still existed. Inbound messages *were* re-authorized per message, so a revoked device couldn't *act*, but it could keep *receiving* public IP, SSID, now playing, open apps and macro progress until the TCP connection dropped.

**PoC.**
1. Pair a phone and open the WebSocket.
2. Force garbage collection between `revoke()` and the kick (`gc.collect()` under load), or make `_kick` raise.
3. The phone keeps receiving `{"t":"state", "net": {"ip": ..., "ssid": ...}, "np": {...}}` every 2 s after **Revoke** was clicked.

**Impact.** *Technical:* session revocation is incomplete (CWE-613); information keeps leaking to a device the owner has explicitly removed. *Business:* a lost or stolen phone keeps receiving telemetry about engagement activity (VPN egress, tools running) after revocation.

**Remediation (applied).** All background work goes through `Controller._spawn()`, which keeps a strong reference until the task finishes. `_send_all()` checks every socket against the live device list on each broadcast and closes revoked ones with code `4001`, whether or not the kick task ran.
**Regression test:** `test_revocation_is_immediate`.

---

### LO-03: `config.json` ownership and permissions not enforced (Low)

**Technical summary.** Loadout created `config.json` as `0600`, but a copy made with an editor or `cp` kept the umask permissions (`0644`/`0664`). The loader accepted any owner or mode, and this file defines which commands run.

**PoC.** `chmod 666 config.json` → another local account adds `"x": {"type":"shell","argv":["/bin/sh","-c","…"],"confirm":false}` and sets `allow_shell_actions: true` → the next key press runs it as the victim.

**Impact.** *Technical:* local code execution as the Loadout user via config tampering (CWE-732). *Business:* low, because it needs local access and a loosened mode; the app folder was already `0700`.

**Remediation (applied).** `_check_owner_and_mode()` refuses the file if it's owned by another UID or is group/world-writable, and silently tightens read bits to `0600`. Windows relies on the per-user `%APPDATA%` ACL.
**Regression tests:** `test_group_writable_config_refused`, `test_private_keys_not_world_readable`.

---

### LO-04: No limit on WebSocket connections per device (Low)

**Technical summary.** An authenticated device could open unlimited sockets. Each one receives a broadcast every 2 s and holds rate-limit buckets.
**PoC.** `for i in $(seq 500); do websocat -H 'Cookie: __Host-loadout=…' wss://pc:8443/ws & done` → CPU and memory grow linearly.
**Impact.** *Technical:* resource exhaustion (CWE-770) by a paired device. *Business:* the deck stops responding.
**Remediation (applied).** `MAX_SOCKETS_PER_DEVICE = 3`; the fourth connection gets HTTP 429. **Test:** `test_ws_connection_cap_per_device`.

### LO-05: Deeply nested JSON caused an unhandled `RecursionError` (Low)

**Technical summary.** `json.loads` raises `RecursionError` (not `ValueError`) on deeply nested input that's still under the 32 KB frame limit. The exception escaped the message loop and killed that session's handler.
**PoC.** Send `"[" * 15000 + "]" * 15000` over the socket → the handler crashes and the socket closes.
**Impact.** Denial of service limited to the attacker's own session; noisy tracebacks in logs (CWE-674).
**Remediation (applied).** `RecursionError` is caught alongside `ValueError` and answered with `Bad message`; the session continues. **Test:** `test_deeply_nested_json_does_not_kill_session`.

### LO-06: Unbounded response bodies and followed redirects from third-party APIs (Low)

**Technical summary.** The public IP and weather collectors called `r.json()` on the whole response body and followed redirects.
**PoC.** A compromised or spoofed provider replies `302 → http://attacker/` with a multi-GB body → memory exhaustion in the server process.
**Impact.** Denial of service of the deck from upstream (CWE-400); privacy loss from redirect chains.
**Remediation (applied).** `allow_redirects=False`, a 64 KB read cap, explicit `json.loads`; the provider URL must be `https://` (validated in config).

### LO-07: Qt auto-detected rich text in approval dialogs (Low)

**Technical summary.** `QMessageBox.setText` uses `Qt::AutoText`, so strings that look like HTML are rendered as rich text. Pairing prompts include the phone-supplied device name. The server's name sanitizer already strips `<` and `>`, so this was **not exploitable**, but the protection rested on one control.
**PoC (with the sanitizer removed).** Device name `<h1>Windows Update</h1><p>Click Allow to continue` → the approval dialog shows convincing fake content.
**Impact.** Spoofing of a security prompt (CWE-451).
**Remediation (applied).** `setTextFormat(Qt.PlainText)` on all approval dialogs; **Deny** is the default and the Escape button; dialogs auto-deny after a timeout. Verified in an offscreen GUI test.

### LO-08: A macro's `close` step could terminate Loadout itself (Low)

**Technical summary.** `close_app()` terminated every process of the user matching a name. A generic name (such as `python.exe` when running from source) also matched Loadout.
**Remediation (applied).** Loadout's own PID is always skipped; only the user's own processes are touched.

### LO-09 … LO-11 (Informational)

- **LO-09:** the LibreHardwareMonitor reader now uses an opener that refuses redirects. The URL is also validated to be `http://127.0.0.1` or `localhost`.
- **LO-10:** minimum versions raised: `aiohttp>=3.14.5` (fixes the 2026 series, including CVE-2026-34525 duplicate Host header, CVE-2026-22815 header memory use, and the absolute-form scheme-spoofing issue) and `pyinstaller>=6.22` (CVE-2025-59042 affects < 6.0). Builds are always `onedir` (the onefile temp-extraction class, CVE-2019-16784). **Tests:** `test_duplicate_host_header_rejected`, `test_absolute_form_request_target_cannot_bypass_host_check`.
- **LO-11:** `audit.log` (device names, IPs, actions) is now `0600`.

## 5. Verified controls (attacks attempted, all blocked)

| Attack | Test | Result |
|---|---|---|
| DNS rebinding (wrong `Host`) | `test_dns_rebinding_wrong_host_rejected` | 421 |
| Duplicate `Host` header smuggling | `test_duplicate_host_header_rejected` | 400/421 |
| Absolute-form request target | `test_absolute_form_request_target_cannot_bypass_host_check` | 400/421 |
| Path traversal / secret file reads (`/../config.json`, `/ca.key`, `/devices.json`, encoded variants) | `test_path_traversal_and_secret_files` | 404, no key material |
| TLS 1.0 / 1.1 downgrade | `test_tls_rejects_legacy_versions` | handshake refused |
| Leaked CA key used to mint certs for `bank.com` / `8.8.8.8` | `test_ca_name_constraints_block_public_names` | OpenSSL: name-constraint violation |
| CSRF on pairing (text/plain form post, foreign Origin) | `test_pair_csrf_simple_request_blocked` | 403 |
| Pairing brute force per IP (6th try) | `test_pair_bruteforce_per_ip_lockout` | 429 + `Retry-After`, even with the correct code |
| Distributed brute force (25 IPs) | `test_pair_global_lockout_disables_pairing` | pairing disabled until re-enabled on the PC |
| Pairing code replay / token collected twice | `test_pair_code_single_use_and_token_once` | refused |
| Polling someone else's pairing ID from another IP | `test_pair_poll_bound_to_requesting_ip` | `expired` |
| Pairing without a human on the PC | `test_pair_requires_pc_approval` | stays `pending` / `denied` |
| Cookie theft or weakening | `test_cookie_flags_and_token_hashed_at_rest` | `__Host-`, Secure, HttpOnly, SameSite=Strict; only the hash on disk |
| Cross-site WebSocket hijacking (`evil.com`, `null`, `http://` origins) | `test_cross_site_websocket_hijacking_blocked` | 403 |
| WebSocket with no or forged token | `test_ws_without_cookie_rejected`, `test_ws_forged_token_rejected` | 401 |
| Command injection via `press` / `media` / `add_app` payloads | `test_command_injection_attempts_do_nothing` | no action run |
| Layout tampering (unknown IDs, CSS injection in color, >18 keys, >6 pages, wrong types) | `test_layout_tampering_rejected` | rejected, file unchanged |
| Creating actions through a layout message | `test_layout_cannot_create_actions` | ignored |
| Client-supplied path when adding a discovered app | `test_discovered_app_add_uses_server_side_path_only` | server-side path used |
| Path/argv disclosure to the phone | `test_hello_never_exposes_paths_or_commands` | none sent |
| Shell action while disabled | `test_shell_action_refused_when_disabled` | refused |
| Confirm-on-PC bypass | `test_confirm_on_pc_denied_by_default_timeout_or_deny` | not run |
| Press flooding | `test_press_rate_limit` | rate-limited |
| Oversized frame (64 KB) | `test_oversized_message_closes_socket` | closed |
| Client from outside the LAN subnet | `test_remote_outside_lan_subnet_rejected` | 403 |
| Presses while paused | `test_paused_blocks_presses` | refused |
| Server on an untrusted network | `test_untrusted_network_stops_server` | server off |
| **Stored XSS** via page name, action name, media title/artist, discovered app name (real Chromium) | `test_no_xss_from_any_source` | no execution, no injected elements, payloads shown as text, cookie invisible to JS |
| Malicious config (`javascript:` / `file:` URLs, relative paths, NUL bytes, string argv, recursive or oversized macros, LHM on a LAN host, public trust subnets, http IP provider, bidi-override names) | `tests/test_config.py` | rejected or sanitized |

### Addendum (3 Dec 2026): HTTPS fallback transport and interface selection

Field testing showed iOS Safari pairing successfully (HTTPS) but never opening the WebSocket, while Android worked. Two changes followed:

- **Polling fallback** (`/api/poll/start`, `/api/poll/{cid}`, `/api/msg/{cid}`). It's used when `wss` doesn't open within 5 s. It reuses every WebSocket control: device cookie on every request, `X-Loadout` on every request, `Origin` on state-changing requests, JSON-only bodies (a text/plain CSRF attempt gets 415), per-connection and per-press rate limits, a per-device cap of 3 (the oldest poll session is replaced), and a 144-bit session ID bound to the device (another device's ID gets 410). Revocation ends polling immediately (401), and idle sessions expire after 45 s. **Tests:** `test_poll_*` (6), `test_browser_fallback.py`.
- **Interface selection** (`choose_lan_ip`): binds only to physical interfaces (tunnels such as `utun`, `wg`, `tun`, `ppp` and `tailscale` are excluded), prefers trusted subnets, and sticks to the current address while it's still valid. This fixes a field issue where the listener moved between `192.168.10.x` and `192.168.1.x` and onto VPN tunnels. **Tests:** `tests/test_netpick.py` (4).
- The leaf certificate's CN is now the `.local` host name instead of the IP; the SAN is unchanged. Existing trust in the CA is unaffected.

### Addendum (3 Dec 2026): Pomodoro timer

New phone command `{"t":"pomo","cmd":…}`. It's accepted only on authenticated WebSocket or poll sessions, under the same rate limits. Only `start|pause|skip|reset|more|set` are recognized; anything else is ignored. `set` goes through `validate_pomodoro` (integers in fixed ranges, booleans rejected as numbers), and invalid input is refused without saving. The timer uses `time.monotonic()` and sends phones seconds remaining, so neither the PC's nor the phone's clock can skew it. Timer exceptions are contained in the loop. PC notices contain only fixed text and numbers. **Tests:** `tests/test_pomodoro.py` (12), `tests/test_browser_pomo.py` (2).

### Addendum (3 Dec 2026): icons, artwork, evidence, meeting mute, updates

| Feature | New surface | Controls | Tests |
|---|---|---|---|
| App icons | `GET /icon/<16 hex>.png` | Paired cookie required (401 otherwise). Route regex allows only 16 hex chars, so no traversal. Only PNGs that pass a magic-byte check and are ≤ 1 MB are cached (`0600`). Rendered from PC-config paths only. Windows passes paths to PowerShell on stdin as JSON, never in the script text | `test_app_icons_served_to_paired_phones_only` |
| Album art | `GET /art/<16 hex>` | Paired cookie required. Bytes are accepted only if they sniff as PNG, JPEG, WebP or GIF (SVG and HTML are refused, so no script runs from an image), ≤ 2 MB, at most 4 kept in memory. Remote fetch is limited to `https://i.scdn.co` (Spotify CDN) with no redirects. `nosniff` + CSP `img-src 'self'` | `test_artwork_*` (8) |
| Evidence capture | `press` with `note` | The phone supplies only note text: cleaned (control and bidi characters removed), capped at 2000 characters, and written inside a Markdown fence longer than any backtick run in the note, so it can't render links, images or HTML. Folder comes from config; filenames are generated on the PC (`../` refused); `open(…, "x")` never overwrites. The SHA-256 of the PNG is recorded for chain of custody | `test_capture_*`, `test_note_*`, `test_evidence_key_over_websocket`, browser |
| Teams mute | Outbound `ws://127.0.0.1:8124` | Loopback only. Messages are capped at 64 KB and parsed as data. The pairing token is accepted only if it matches `[A-Za-z0-9._~+/=-]{8,512}` and is stored `0600`. The connection is attempted only while a Teams process runs | `test_teams_messages_parsed_and_token_saved_privately` |
| Zoom mute (macOS) | `osascript` System Events | Two fixed scripts picked by a boolean; no phone data reaches AppleScript | `test_mic_key_drives_meeting_mute_not_system_mic` |
| Update notifier | Outbound HTTPS to GitHub | HTTPS and GitHub hosts only, redirects included (`api.github.com`, `github.com`, `objects/release-assets.githubusercontent.com`). The repo name is validated. Downloads are capped at 400 MB and written with `x` mode, and SHA-256 is verified against `SHA256SUMS`; on a mismatch the file is deleted. Nothing is ever executed | `test_update_*`, `test_updater_only_talks_to_github_over_https` (5) |
| Release job | CI `contents: write` | Only the release job has write permission, and it doesn't check out or run repo code; it only downloads the built artifacts. Actions are SHA-pinned. Each zip gets a Sigstore build-provenance attestation | – |

**Residual (R11):** `SHA256SUMS` comes from the same release as the zip. It catches corruption and CDN tampering, but not a compromised GitHub account. The provenance attestation (`gh attestation verify`) ties the zip to this workflow run; code signing (recommendation 1) remains the stronger fix.
**Residual (R12):** the Teams third-party API is reverse-engineered and unofficial. Microsoft has announced the retirement of legacy third-party meeting-control APIs (Message Center MC1266901) without saying which interfaces are affected, so this feature may stop working without warning. The Mic key then falls back to the system microphone.

## 6. Residual risks (accepted)

| # | Risk | Rationale / mitigation |
|---|---|---|
| R1 | The CA private key is stored unencrypted (`0600` on macOS; user-profile ACL on Windows) | Name constraints limit a leaked key to private IPs and `.local`. Future: DPAPI / Keychain |
| R2 | CSP allows `style-src 'unsafe-inline'` | Needed for per-key colors. `script-src 'self'` stays strict; XSS was tested dynamically |
| R3 | On macOS without Location permission the SSID is unknown, so the trusted-network check is subnet-only | Grant Location. Future: pin the gateway MAC |
| R4 | An unlocked, paired phone left unattended can use the deck | `confirm: true` on sensitive keys, Pause, Revoke, 90-day idle expiry |
| R5 | Actions run with the user's privileges | By design; editing config already requires that user. Shell actions are off by default and need confirmation |
| R6 | ipinfo.io and Open-Meteo see your public IP and coarse location | Both can be turned off or pointed at another provider |
| R7 | LibreHardwareMonitor's own web server is unauthenticated | The README says to bind it to `127.0.0.1`; Loadout refuses non-localhost URLs |
| R8 | Unsigned binaries (SmartScreen / Gatekeeper prompts) | Hash-locked CI builds from SHA-pinned actions with `contents: read`. Recommend Authenticode / Developer ID signing and notarization |
| R9 | LAN denial of service (slowloris, triggering the pairing lockout) | The lockout fails safe (pairing disabled); acceptable for a LAN tool |
| R10 | Pairing approval depends on the user reading the dialog | The dialog shows the device name and IP, defaults to Deny, and auto-denies |

## 7. SAST triage (false positives and accepted)

| Tool / rule | Hits | Disposition |
|---|---|---|
| bandit B104 (bind all interfaces) | 1 | False positive: `"0.0.0.0"` is the `route print` filter argument. Annotated |
| bandit B110 / B112 (try/except/pass) | 9 | Accepted: telemetry loops must never crash the server; failures show as `–` on the phone |
| semgrep `insecure-innerhtml` / `insecure-document-method` | 62 | Audited: every dynamic value goes through `esc()`, `col()` (hex allowlist) or `icn()` (icon allowlist). Confirmed with the Chromium XSS test |
| semgrep `dangerous-subprocess-use-audit` / `dangerous-spawn-process-audit` | 3 | Accepted: argv lists only, `shell=False`, executables by absolute system path, args from PC config only |
| semgrep `jquery-insecure-selector` | 3 | False positive: `$` is `getElementById`, not jQuery |
| semgrep `list-modify-while-iterate` | 1 | Not exploitable (it returned immediately); refactored for clarity anyway |
| semgrep `insecure-file-permissions`, `return-in-init`, `is-function-without-parentheses`, `arbitrary-sleep`, `dynamic-urllib-use-detected` | 5 | False positives (`0o700`, a Qt lambda, the `is_private` property, a CLI loop, a localhost-validated URL) |

## 8. Recommendations before wider use

1. Sign the binaries (Authenticode; Apple Developer ID plus notarization) so users never learn to click through warnings.
2. Move the CA key into the OS keystore (DPAPI / Keychain), per R1.
3. Pin the trusted network by gateway MAC as well as subnet and SSID, per R3.
4. Mark these keys `"confirm": true`: shell, VPN-down and "close" macros.
5. Re-run `pip-audit` and re-lock (`uv pip compile --generate-hashes`) monthly. The CI already fails on known CVEs.
