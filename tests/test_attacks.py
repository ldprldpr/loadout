"""Live attack tests against a running Loadout server. Each test names the attack it models."""
from __future__ import annotations

import asyncio
import json
import shutil
import ssl
import sys
import subprocess
import time

import aiohttp
import pytest
from cryptography import x509

from conftest import base, origin, pair, recv_until, run, ssl_ctx, ws_connect


# ------------------------------------------------------------------ transport / headers

def test_security_headers_present(server):
    async def go():
        async with aiohttp.ClientSession() as s:
            r = await s.get(base(server) + "/", ssl=ssl_ctx(server))
            assert r.status == 200
            h = r.headers
            assert "script-src 'self'" in h["Content-Security-Policy"]
            assert "frame-ancestors 'none'" in h["Content-Security-Policy"]
            assert h["X-Frame-Options"] == "DENY"
            assert h["X-Content-Type-Options"] == "nosniff"
            assert h["Referrer-Policy"] == "no-referrer"
            assert "<script>" not in (await r.text()).replace('<script src="/app.js"></script>', "")
    run(go())


def test_dns_rebinding_wrong_host_rejected(server):
    """Attacker page on evil.com rebinds DNS to the PC's IP: Host header still says evil.com."""
    async def go():
        async with aiohttp.ClientSession() as s:
            r = await s.get(base(server) + "/api/session", headers={"Host": "evil.com", "X-Loadout": "1"},
                            ssl=ssl_ctx(server), server_hostname="127.0.0.1")
            assert r.status == 421
    run(go())


@pytest.mark.parametrize("path", ["/../config.json", "/%2e%2e/config.json", "/app.js/../../devices.json",
                                  "/devices.json", "/ca.key", "/server.key", "/audit.log"])
def test_path_traversal_and_secret_files(server, path):
    async def go():
        async with aiohttp.ClientSession() as s:
            r = await s.get(base(server) + path, ssl=ssl_ctx(server))
            body = await r.read()
            assert r.status in (404, 403, 421), (path, r.status)
            assert b"PRIVATE KEY" not in body and b'"h":' not in body
    run(go())


def test_tls_rejects_legacy_versions(server):
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    try:
        ctx.maximum_version = ssl.TLSVersion.TLSv1_1
        ctx.minimum_version = ssl.TLSVersion.TLSv1
    except ValueError:
        pytest.skip("local OpenSSL cannot offer TLS 1.1")

    async def go():
        async with aiohttp.ClientSession() as s:
            with pytest.raises((aiohttp.ClientError, ssl.SSLError)):
                await s.get(base(server) + "/", ssl=ctx)
    run(go())


@pytest.mark.skipif(shutil.which("openssl") is None, reason="needs the openssl CLI")
def test_ca_name_constraints_block_public_names(server, tmp_path):
    """If the CA key leaked, could it mint a trusted cert for a public site? It must not."""
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    import datetime as dt
    import ipaddress
    ca_key = serialization.load_pem_private_key((server.dir / "ca.key").read_bytes(), None)
    ca = x509.load_pem_x509_certificate((server.dir / "ca.crt").read_bytes())
    nc = ca.extensions.get_extension_for_class(x509.NameConstraints)
    assert nc.critical
    k = ec.generate_private_key(ec.SECP256R1())
    now = dt.datetime.now(dt.timezone.utc)
    leaf = (x509.CertificateBuilder().subject_name(x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "bank.com")]))
            .issuer_name(ca.subject).public_key(k.public_key()).serial_number(1)
            .not_valid_before(now).not_valid_after(now + dt.timedelta(days=1))
            .add_extension(x509.SubjectAlternativeName([x509.DNSName("bank.com"),
                                                        x509.IPAddress(ipaddress.ip_address("8.8.8.8"))]), False)
            .sign(ca_key, hashes.SHA256()))
    lp = tmp_path / "evil.pem"
    lp.write_bytes(leaf.public_bytes(serialization.Encoding.PEM))
    cp = subprocess.run(["openssl", "verify", "-CAfile", str(server.dir / "ca.crt"), str(lp)],
                        capture_output=True, text=True)
    assert cp.returncode != 0
    assert "subtree" in (cp.stdout + cp.stderr).lower() or "name constraint" in (cp.stdout + cp.stderr).lower()


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX permission bits")
def test_private_keys_not_world_readable(server):
    import os

    async def go():
        async with aiohttp.ClientSession() as s:
            await pair(server, s)
    run(go())
    for f in ("ca.key", "server.key", "devices.json", "config.json"):
        mode = os.stat(server.dir / f).st_mode & 0o777
        assert mode & 0o077 == 0, (f, oct(mode))


# ------------------------------------------------------------------ pairing

def test_pair_csrf_simple_request_blocked(server):
    """A malicious page in the phone's browser tries a cross-site form POST to /api/pair."""
    async def go():
        async with aiohttp.ClientSession() as s:
            code, _ = server.pairing.current()
            r = await s.post(base(server) + "/api/pair", data=f'{{"code":"{code}"}}',
                             headers={"Content-Type": "text/plain", "Origin": "https://evil.com"}, ssl=ssl_ctx(server))
            assert r.status == 403
            r = await s.post(base(server) + "/api/pair", json={"code": code},
                             headers={"X-Loadout": "1", "Origin": "https://evil.com"}, ssl=ssl_ctx(server))
            assert r.status == 403
    run(go())


def test_pair_bruteforce_per_ip_lockout(server):
    async def go():
        async with aiohttp.ClientSession() as s:
            h = {"X-Loadout": "1", "Origin": origin(server)}
            real, _ = server.pairing.current()
            wrong = "000000" if real != "000000" else "111111"
            for _ in range(5):
                r = await s.post(base(server) + "/api/pair", json={"code": wrong}, headers=h, ssl=ssl_ctx(server))
                assert r.status == 403
            real, _ = server.pairing.current()
            r = await s.post(base(server) + "/api/pair", json={"code": real}, headers=h, ssl=ssl_ctx(server))
            assert r.status == 429 and "Retry-After" in r.headers  # even the right code is refused now
    run(go())


def test_pair_global_lockout_disables_pairing(server):
    for i in range(25):
        server.pairing.attempt("999999" if server.pairing.current()[0] != "999999" else "888888",
                               "x", f"10.0.0.{i}", "ua")
    res = server.pairing.attempt(server.pairing.current()[0], "x", "10.0.1.1", "ua")
    assert "error" in res and server.pairing.enabled is False


def test_pair_code_single_use_and_token_once(server):
    async def go():
        async with aiohttp.ClientSession() as s:
            code, _ = server.pairing.current()
            h = {"X-Loadout": "1", "Origin": origin(server)}
            r = await s.post(base(server) + "/api/pair", json={"code": code}, headers=h, ssl=ssl_ctx(server))
            pid = (await r.json())["pending"]
            r2 = await s.post(base(server) + "/api/pair", json={"code": code}, headers=h, ssl=ssl_ctx(server))
            assert r2.status == 403  # replay of the same code
            server.pairing.decide(pid, True)
            p1 = await (await s.get(base(server) + "/api/pair/" + pid, headers={"X-Loadout": "1"}, ssl=ssl_ctx(server))).json()
            p2 = await (await s.get(base(server) + "/api/pair/" + pid, headers={"X-Loadout": "1"}, ssl=ssl_ctx(server))).json()
            assert p1["state"] == "approved" and p2["state"] != "approved"
    run(go())


def test_pair_poll_bound_to_requesting_ip(server):
    res = server.pairing.attempt(server.pairing.current()[0], "x", "10.0.0.5", "ua")
    server.pairing.decide(res["pending"], True)
    assert server.pairing.poll(res["pending"], "10.0.0.6")["state"] == "expired"
    assert server.pairing.poll(res["pending"], "10.0.0.5")["state"] == "approved"


def test_pair_requires_pc_approval(server):
    res = server.pairing.attempt(server.pairing.current()[0], "x", "10.0.0.7", "ua")
    assert server.pairing.poll(res["pending"], "10.0.0.7")["state"] == "pending"
    server.pairing.decide(res["pending"], False)
    assert server.pairing.poll(res["pending"], "10.0.0.7")["state"] == "denied"


def test_cookie_flags_and_token_hashed_at_rest(server):
    async def go():
        async with aiohttp.ClientSession() as s:
            code, _ = server.pairing.current()
            r = await s.post(base(server) + "/api/pair", json={"code": code},
                             headers={"X-Loadout": "1", "Origin": origin(server)}, ssl=ssl_ctx(server))
            pid = (await r.json())["pending"]
            server.pairing.decide(pid, True)
            r = await s.get(base(server) + "/api/pair/" + pid, headers={"X-Loadout": "1"}, ssl=ssl_ctx(server))
            sc = r.headers["Set-Cookie"]
            for flag in ("__Host-loadout=", "Secure", "HttpOnly", "SameSite=Strict", "Path=/"):
                assert flag in sc, sc
            assert "Domain" not in sc
            token = r.cookies["__Host-loadout"].value
            assert len(token) >= 40
            assert token not in (server.dir / "devices.json").read_text()
    run(go())


# ------------------------------------------------------------------ websocket authn/authz

def test_ws_without_cookie_rejected(server):
    async def go():
        async with aiohttp.ClientSession() as s:
            with pytest.raises(aiohttp.WSServerHandshakeError) as e:
                await ws_connect(server, s, None)
            assert e.value.status == 401
    run(go())


def test_ws_forged_token_rejected(server):
    async def go():
        async with aiohttp.ClientSession() as s:
            with pytest.raises(aiohttp.WSServerHandshakeError) as e:
                await ws_connect(server, s, "A" * 43)
            assert e.value.status == 401
    run(go())


def test_cross_site_websocket_hijacking_blocked(server):
    """Victim phone has a valid cookie and visits evil.com, which opens wss://pc/ws."""
    async def go():
        async with aiohttp.ClientSession() as s:
            tok = await pair(server, s)
            for bad in ("https://evil.com", "null", f"http://127.0.0.1:{server.test_port}"):
                with pytest.raises(aiohttp.WSServerHandshakeError) as e:
                    await ws_connect(server, s, tok, org=bad)
                assert e.value.status == 403
    run(go())


def test_hello_never_exposes_paths_or_commands(server):
    async def go():
        async with aiohttp.ClientSession() as s:
            tok = await pair(server, s)
            ws = await ws_connect(server, s, tok)
            hello = await recv_until(ws, lambda d: d.get("t") == "hello")
            blob = json.dumps(hello)
            for leak in ("/bin/echo", "pwned", "argv", '"path"', "cmd.exe", "/opt/burp"):
                assert leak not in blob, leak
            await ws.close()
    run(go())


def test_shell_action_refused_when_disabled(server):
    async def go():
        async with aiohttp.ClientSession() as s:
            tok = await pair(server, s)
            ws = await ws_connect(server, s, tok)
            await ws.send_json({"t": "press", "id": "danger"})
            m = await recv_until(ws, lambda d: d.get("t") == "toast")
            assert m["warn"] and "turned off" in m["m"]
            await ws.close()
    run(go())


def test_confirm_on_pc_denied_by_default_timeout_or_deny(server):
    async def go():
        async with aiohttp.ClientSession() as s:
            tok = await pair(server, s)
            ws = await ws_connect(server, s, tok)
            await ws.send_json({"t": "press", "id": "needs_ok"})
            req = None
            for _ in range(60):
                while not server.requests.empty():
                    r = server.requests.get_nowait()
                    if r["kind"] == "confirm":
                        req = r
                if req:
                    break
                await asyncio.sleep(0.05)
            assert req["kind"] == "confirm"
            server.answer(req["id"], False)
            m = await recv_until(ws, lambda d: d.get("t") == "toast")
            assert "Not approved" in m["m"]
            assert not any(c[0] == "url" for c in server.fake.calls)
            await ws.close()
    run(go())


@pytest.mark.parametrize("payload", [
    {"t": "press", "id": "../../etc/passwd"},
    {"t": "press", "id": {"type": "shell", "argv": ["/bin/sh"]}},
    {"t": "press", "id": "x" * 500},
    {"t": "press"},
    {"t": "media", "cmd": "rm -rf /"},
    {"t": "add_app", "id": "d_notreal"},
])
def test_command_injection_attempts_do_nothing(server, payload):
    async def go():
        async with aiohttp.ClientSession() as s:
            tok = await pair(server, s)
            ws = await ws_connect(server, s, tok)
            before = len(server.fake.calls)
            await ws.send_json(payload)
            await ws.send_json({"t": "ping"})
            await recv_until(ws, lambda d: d.get("t") == "pong")
            await asyncio.sleep(0.3)
            assert len(server.fake.calls) == before
            await ws.close()
    run(go())


@pytest.mark.parametrize("pages", [
    [{"n": "x", "slots": [{"k": "not_an_action", "c": None}]}],
    [{"n": "x", "slots": [{"k": "browser", "c": "red;background:url(//evil)"}]}],
    [{"n": "x", "slots": [{"k": "browser", "c": None}] * 19}],
    [{"n": f"p{i}", "slots": []} for i in range(7)],
    [{"n": "", "slots": []}],
    "not a list",
])
def test_layout_tampering_rejected(server, pages):
    async def go():
        async with aiohttp.ClientSession() as s:
            tok = await pair(server, s)
            ws = await ws_connect(server, s, tok)
            await recv_until(ws, lambda d: d.get("t") == "hello")
            before = json.loads((server.dir / "config.json").read_text())["pages"]
            await ws.send_json({"t": "layout", "pages": pages, "look": {}})
            m = await recv_until(ws, lambda d: d.get("t") == "toast")
            assert m["warn"] and m["m"].startswith("Not saved")
            assert json.loads((server.dir / "config.json").read_text())["pages"] == before
            await ws.close()
    run(go())


def test_layout_cannot_create_actions(server):
    async def go():
        async with aiohttp.ClientSession() as s:
            tok = await pair(server, s)
            ws = await ws_connect(server, s, tok)
            await recv_until(ws, lambda d: d.get("t") == "hello")
            await ws.send_json({"t": "layout", "pages": [{"n": "x", "slots": [{"k": "browser", "c": None}]}],
                                "look": {"theme": "ocean"}, "actions": {"evil": {"type": "shell", "argv": ["/bin/sh"]}}})
            await recv_until(ws, lambda d: d.get("t") == "layout")
            assert "evil" not in json.loads((server.dir / "config.json").read_text())["actions"]
            await ws.close()
    run(go())


def test_discovered_app_add_uses_server_side_path_only(server):
    async def go():
        async with aiohttp.ClientSession() as s:
            tok = await pair(server, s)
            ws = await ws_connect(server, s, tok)
            hello = await recv_until(ws, lambda d: d.get("t") == "hello" and d.get("disc"))
            did = hello["disc"][0]["id"]
            await ws.send_json({"t": "add_app", "id": did, "path": "/bin/sh"})
            await recv_until(ws, lambda d: d.get("t") == "hello" and did in d.get("lib", {}))
            a = json.loads((server.dir / "config.json").read_text())["actions"][did]
            assert a["path"] == "/opt/burp/burp"
            await ws.close()
    run(go())


def test_revocation_is_immediate(server):
    async def go():
        async with aiohttp.ClientSession() as s:
            tok = await pair(server, s)
            ws = await ws_connect(server, s, tok)
            await recv_until(ws, lambda d: d.get("t") == "hello")
            did = server.devices.public_list()[-1]["id"]
            server.revoke(did)
            m = await recv_until(ws, lambda d: d.get("t") == "revoked" or d.get("_closed"))
            assert m.get("t") == "revoked" or m.get("_closed")
            with pytest.raises(aiohttp.WSServerHandshakeError):
                await ws_connect(server, s, tok)
    run(go())


def test_press_rate_limit(server):
    async def go():
        async with aiohttp.ClientSession() as s:
            tok = await pair(server, s)
            ws = await ws_connect(server, s, tok)
            for _ in range(30):
                await ws.send_json({"t": "press", "id": "browser"})
            seen = []
            end = time.monotonic() + 3
            while time.monotonic() < end:
                try:
                    msg = await asyncio.wait_for(ws.receive(), 0.5)
                except asyncio.TimeoutError:
                    break
                if msg.type == aiohttp.WSMsgType.TEXT:
                    seen.append(json.loads(msg.data).get("m"))
            assert any(m in ("Too many presses", "Slow down") for m in seen)
            assert len([c for c in server.fake.calls if c[0] == "url"]) <= 12
            await ws.close()
    run(go())


def test_oversized_message_closes_socket(server):
    async def go():
        async with aiohttp.ClientSession() as s:
            tok = await pair(server, s)
            ws = await ws_connect(server, s, tok)
            await ws.send_str("x" * (64 * 1024))
            m = await recv_until(ws, lambda d: d.get("_closed"), timeout=5)
            assert m.get("_closed")
    run(go())


def test_remote_outside_lan_subnet_rejected(server):
    import ipaddress
    server.subnet = ipaddress.ip_network("127.0.0.1/32")

    async def go():
        conn = aiohttp.TCPConnector(local_addr=("127.0.0.2", 0))
        async with aiohttp.ClientSession(connector=conn) as s:
            r = await s.get(base(server) + "/", ssl=ssl_ctx(server))
            assert r.status == 403
    run(go())


def test_paused_blocks_presses(server):
    async def go():
        async with aiohttp.ClientSession() as s:
            tok = await pair(server, s)
            ws = await ws_connect(server, s, tok)
            server.set_paused(True)
            await ws.send_json({"t": "press", "id": "browser"})
            m = await recv_until(ws, lambda d: d.get("t") == "toast")
            assert "Paused" in m["m"]
            assert not server.fake.calls
            server.set_paused(False)
            await ws.close()
    run(go())


def test_untrusted_network_stops_server(server):
    server.store.data["server"]["trusted_networks"]["subnets"] = ["192.168.50.0/24"]
    server.call(server._start_site())
    assert server.running is False and "Untrusted" in server.reason


# ------------------------------------------------------------------ added after review fixes

def test_first_run_requires_explicit_trust(tmp_path, monkeypatch):
    import ipaddress as _ip
    import time as _t
    from loadout import security as _sec
    from loadout.config import default_config
    from loadout.server import Controller
    from conftest import FakePlatform, free_port
    monkeypatch.setattr(_sec, "PRIVATE_NETS", _sec.PRIVATE_NETS + [_ip.ip_network("127.0.0.0/8")])
    cfg = default_config()
    cfg["server"]["port"] = free_port()
    cfg["integrations"]["public_ip"]["enabled"] = cfg["integrations"]["weather"]["enabled"] = False
    (tmp_path / "config.json").write_text(json.dumps(cfg))
    ctl = Controller(directory=tmp_path, plat=FakePlatform(), bind_ip="127.0.0.1")
    ctl.start()
    _t.sleep(1.5)
    try:
        assert ctl.running is False and "Trust this network" in ctl.reason
        ctl.trust_current_network()
        for _ in range(50):
            if ctl.running:
                break
            _t.sleep(0.1)
        assert ctl.running
    finally:
        ctl.shutdown()


def test_duplicate_host_header_rejected(server):
    """CVE-2026-34525 class: smuggle a second Host header past the DNS-rebinding check."""
    import socket as _s
    ctx = ssl_ctx(server)
    raw = _s.create_connection(("127.0.0.1", server.test_port))
    tls = ctx.wrap_socket(raw, server_hostname="127.0.0.1")
    tls.sendall(f"GET /api/session HTTP/1.1\r\nHost: 127.0.0.1:{server.test_port}\r\nHost: evil.com\r\n"
                "X-Loadout: 1\r\nConnection: close\r\n\r\n".encode())
    resp = b""
    while True:
        chunk = tls.recv(4096)
        if not chunk:
            break
        resp += chunk
    tls.close()
    status = int(resp.split(b" ", 2)[1])
    assert status in (400, 421), resp[:200]


def test_absolute_form_request_target_cannot_bypass_host_check(server):
    import socket as _s
    tls = ssl_ctx(server).wrap_socket(_s.create_connection(("127.0.0.1", server.test_port)), server_hostname="127.0.0.1")
    tls.sendall(b"GET http://evil.com/api/session HTTP/1.1\r\nHost: evil.com\r\nX-Loadout: 1\r\nConnection: close\r\n\r\n")
    resp = tls.recv(4096)
    tls.close()
    assert int(resp.split(b" ", 2)[1]) in (400, 421)


def test_ws_connection_cap_per_device(server):
    async def go():
        async with aiohttp.ClientSession() as s:
            tok = await pair(server, s)
            socks = [await ws_connect(server, s, tok) for _ in range(3)]
            with pytest.raises(aiohttp.WSServerHandshakeError) as e:
                await ws_connect(server, s, tok)
            assert e.value.status == 429
            for w in socks:
                await w.close()
    run(go())


def test_deeply_nested_json_does_not_kill_session(server):
    async def go():
        async with aiohttp.ClientSession() as s:
            tok = await pair(server, s)
            ws = await ws_connect(server, s, tok)
            await ws.send_str("[" * 15000 + "]" * 15000)
            m = await recv_until(ws, lambda d: d.get("t") == "err")
            assert m["m"] == "Bad message"
            await ws.send_json({"t": "ping"})
            await recv_until(ws, lambda d: d.get("t") == "pong")
            await ws.close()
    run(go())


# ------------------------------------------------------------ HTTP fallback transport (iOS wss workaround)

async def _poll_start(server, s, tok, org=None, xhr=True):
    h = {"Cookie": f"__Host-loadout={tok}", "Origin": org or origin(server)}
    if xhr:
        h["X-Loadout"] = "1"
    return await s.post(base(server) + "/api/poll/start", headers=h, ssl=ssl_ctx(server))


async def _poll(server, s, tok, cid):
    r = await s.get(base(server) + f"/api/poll/{cid}", headers={"Cookie": f"__Host-loadout={tok}", "X-Loadout": "1"},
                    ssl=ssl_ctx(server))
    return r.status, (await r.json() if r.status == 200 else None)


def test_poll_requires_auth_header_and_origin(server):
    async def go():
        async with aiohttp.ClientSession() as s:
            tok = await pair(server, s)
            assert (await _poll_start(server, s, "A" * 43)).status == 401
            assert (await _poll_start(server, s, tok, xhr=False)).status == 403
            assert (await _poll_start(server, s, tok, org="https://evil.com")).status == 403
            r = await _poll_start(server, s, tok)
            assert r.status == 200
    run(go())


def test_poll_session_works_end_to_end(server):
    async def go():
        async with aiohttp.ClientSession() as s:
            tok = await pair(server, s)
            cid = (await (await _poll_start(server, s, tok)).json())["cid"]
            st, j = await _poll(server, s, tok, cid)
            kinds = [m["t"] for m in j["msgs"]]
            assert st == 200 and "hello" in kinds and "state" in kinds
            blob = json.dumps(j)
            assert "/bin/echo" not in blob and '"path"' not in blob
            r = await s.post(base(server) + f"/api/msg/{cid}", json={"t": "press", "id": "browser"},
                             headers={"Cookie": f"__Host-loadout={tok}", "X-Loadout": "1", "Origin": origin(server)},
                             ssl=ssl_ctx(server))
            assert r.status == 200
            for _ in range(20):
                if any(c[0] == "url" for c in server.fake.calls):
                    break
                await asyncio.sleep(0.1)
            assert any(c[0] == "url" for c in server.fake.calls)
    run(go())


def test_poll_msg_csrf_and_shell_still_blocked(server):
    async def go():
        async with aiohttp.ClientSession() as s:
            tok = await pair(server, s)
            cid = (await (await _poll_start(server, s, tok)).json())["cid"]
            h = {"Cookie": f"__Host-loadout={tok}", "X-Loadout": "1"}
            r = await s.post(base(server) + f"/api/msg/{cid}", json={"t": "press", "id": "browser"},
                             headers={**h, "Origin": "https://evil.com"}, ssl=ssl_ctx(server))
            assert r.status == 403
            r = await s.post(base(server) + f"/api/msg/{cid}", data='{"t":"press","id":"browser"}',
                             headers={**h, "Origin": origin(server), "Content-Type": "text/plain"}, ssl=ssl_ctx(server))
            assert r.status == 415
            await s.post(base(server) + f"/api/msg/{cid}", json={"t": "press", "id": "danger"},
                         headers={**h, "Origin": origin(server)}, ssl=ssl_ctx(server))
            await asyncio.sleep(0.3)
            st, j = await _poll(server, s, tok, cid)
            assert any(m.get("t") == "toast" and "turned off" in m.get("m", "") for m in j["msgs"])
            assert not any(c[0] == "url" for c in server.fake.calls)
    run(go())


def test_poll_session_bound_to_device(server):
    async def go():
        async with aiohttp.ClientSession() as s1, aiohttp.ClientSession() as s2:
            tok1 = await pair(server, s1)
            tok2 = await pair(server, s2)
            cid1 = (await (await _poll_start(server, s1, tok1)).json())["cid"]
            st, _ = await _poll(server, s2, tok2, cid1)  # other device using a stolen/guessed cid
            assert st == 410
            st, _ = await _poll(server, s2, tok2, "x" * 24)
            assert st == 410
    run(go())


def test_poll_revocation_is_immediate(server):
    async def go():
        async with aiohttp.ClientSession() as s:
            tok = await pair(server, s)
            cid = (await (await _poll_start(server, s, tok)).json())["cid"]
            await _poll(server, s, tok, cid)
            did = server.devices.public_list()[-1]["id"]
            server.revoke(did)
            await asyncio.sleep(0.3)
            st, _ = await _poll(server, s, tok, cid)
            assert st == 401
    run(go())


def test_poll_sessions_capped_per_device(server):
    async def go():
        async with aiohttp.ClientSession() as s:
            tok = await pair(server, s)
            cids = [(await (await _poll_start(server, s, tok)).json())["cid"] for _ in range(5)]
            mine = [c for c, m in server._sockets.items() if m["dev"]["name"] == "Test phone"]
            assert len(mine) <= 3
            st, _ = await _poll(server, s, tok, cids[0])  # oldest was replaced
            assert st == 410
    run(go())
