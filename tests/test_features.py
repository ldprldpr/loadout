"""Batch 3: real app icons, album art, disk/battery, evidence capture, meeting mute, updates, screen settings."""
from __future__ import annotations

import asyncio
import io
import json
import os
import stat
from pathlib import Path

import aiohttp
import pytest

from conftest import PNG_1PX, FakePlatform, base, pair, recv_until, run, ssl_ctx, ws_connect
from loadout import evidence, updates
from loadout.config import ConfigError, default_config, validate_config, validate_look, validate_pomodoro
from loadout.meetings import Meetings
from loadout.telemetry import disk_battery, sniff_image


# ------------------------------------------------------------------ config
def test_pomodoro_allows_two_hours_not_more():
    assert validate_pomodoro({"focus": 120})["focus"] == 120
    with pytest.raises(ConfigError):
        validate_pomodoro({"focus": 121})


def test_screen_settings_validated():
    lk = validate_look({"awake": 0, "dim": 5, "night": False})
    assert lk["awake"] is False and lk["dim"] == 5 and lk["night"] is False
    assert validate_look({"dim": 7})["dim"] == 2          # not an allowed choice -> default
    assert validate_look({"dim": True})["dim"] == 2       # bool is not a number here


@pytest.mark.parametrize("repo", ["evil.com/x", "a/b/c", "../x", "owner/", "ow ner/x", "https://github.com/a/b"])
def test_update_repo_must_be_owner_slash_name(repo):
    with pytest.raises(ConfigError):
        validate_config({"updates": {"repo": repo}})


def test_legacy_config_migrates_to_downloads_and_gains_evidence():
    raw = {"actions": {"shot": {"type": "screenshot", "name": "Shot", "dir": "~/Pictures/Loadout"}},
           "pages": [{"n": "P", "slots": [{"k": "shot", "c": None}]}]}
    cfg = validate_config(raw)
    assert cfg["actions"]["shot"]["dir"] == "~/Downloads"
    assert cfg["actions"]["evidence"]["type"] == "evidence"
    assert cfg["actions"]["evidence"]["dir"] == "~/Downloads"


def test_default_evidence_goes_to_downloads():
    assert default_config()["actions"]["evidence"]["dir"] == "~/Downloads"
    assert validate_config(default_config())["actions"]["shot"]["dir"] == "~/Downloads"


# ------------------------------------------------------------------ evidence
def test_note_is_cleaned_and_capped():
    n = evidence.clean_note("a\x00b\u202ec\r\nd" + "x" * 5000)
    assert "\x00" not in n and "\u202e" not in n and "\r" not in n
    assert len(n) == evidence.MAX_NOTE


def test_capture_writes_png_and_fenced_sidecar(tmp_path):
    note = "SQLi in /login\n```\n<img src=https://evil/x> [x](javascript:alert(1))"
    png, md = evidence.capture(FakePlatform(), str(tmp_path), evidence.clean_note(note),
                               {"net": {"ip": "203.0.113.9", "cc": "PH", "vpn": True, "vpn_if": "utun4"},
                                "lan_ip": "192.168.1.5"}, "iPhone")
    text = Path(md).read_text()
    assert Path(png).exists() and Path(png).name.startswith("evidence-")
    assert "203.0.113.9" in text and "up (utun4)" in text and "192.168.1.5" in text
    import hashlib
    assert hashlib.sha256(Path(png).read_bytes()).hexdigest() in text
    fence = "````"  # longer than the note's own ``` so the note can't close it
    assert f"{fence}text\n" in text and text.rstrip().endswith(fence)
    # second capture in the same second never overwrites
    png2, _ = evidence.capture(FakePlatform(), str(tmp_path), "", {}, "iPhone")
    assert png2 != png


def test_screenshot_name_cannot_escape_folder(tmp_path):
    from loadout.platforms.base import Platform
    with pytest.raises(ValueError):
        Platform().screenshot(str(tmp_path), name="../x.png")


def test_evidence_key_over_websocket(server):
    async def go():
        async with aiohttp.ClientSession() as s:
            tok = await pair(server, s)
            ws = await ws_connect(server, s, tok)
            hello = await recv_until(ws, lambda d: d["t"] == "hello")
            assert hello["lib"]["evidence"].get("ev") is True
            await ws.send_str(json.dumps({"t": "press", "id": "evidence", "note": "XSS on /search"}))
            t = await recv_until(ws, lambda d: d["t"] == "toast")
            await ws.close()
            return t
    t = run(go())
    assert "Evidence saved" in t["m"], t
    files = sorted(p.name for p in (server.dir / "evidence").iterdir())
    assert any(f.endswith(".png") for f in files) and any(f.endswith(".md") for f in files)
    md = next((server.dir / "evidence").glob("*.md")).read_text()
    assert "XSS on /search" in md and "Test phone" in md


# ------------------------------------------------------------------ icons + art routes
def test_app_icons_served_to_paired_phones_only(server):
    asyncio.run_coroutine_threadsafe(server._refresh_icons(), server.loop).result(10)
    key = server.icons.key_for(server.store.snapshot()["actions"]["burp"])
    assert key

    async def go():
        async with aiohttp.ClientSession() as s:
            r0 = await s.get(base(server) + f"/icon/{key}.png", ssl=ssl_ctx(server))
            tok = await pair(server, s)
            ws = await ws_connect(server, s, tok)
            hello = await recv_until(ws, lambda d: d["t"] == "hello")
            await ws.close()
            r1 = await s.get(base(server) + f"/icon/{key}.png", ssl=ssl_ctx(server),
                             headers={"Cookie": f"__Host-loadout={tok}"})
            body = await r1.read()
            r2 = await s.get(base(server) + "/icon/..%2f..%2fconfig.json.png", ssl=ssl_ctx(server),
                             headers={"Cookie": f"__Host-loadout={tok}"})
            return r0.status, hello, r1.status, r1.headers, body, r2.status
    st0, hello, st1, hdr, body, st2 = run(go())
    assert st0 == 401
    assert hello["lib"]["burp"]["img"] == key
    assert "path" not in json.dumps(hello["lib"]["burp"])
    assert st1 == 200 and hdr["Content-Type"] == "image/png" and body == PNG_1PX
    assert hdr["X-Content-Type-Options"] == "nosniff"
    assert st2 == 404


@pytest.mark.parametrize("data", [b"<svg onload=alert(1)>", b"<html>", b"GIF87", b"", b"\x89PNG" + b"x" * 10])
def test_artwork_rejects_non_images(server, data):
    assert server.telemetry.store_art(data) is None


def test_artwork_png_served_with_sniffed_type(server):
    k = server.telemetry.store_art(PNG_1PX)
    assert k and sniff_image(PNG_1PX) == "image/png"

    async def go():
        async with aiohttp.ClientSession() as s:
            r0 = await s.get(base(server) + f"/art/{k}", ssl=ssl_ctx(server))
            tok = await pair(server, s)
            r1 = await s.get(base(server) + f"/art/{k}", ssl=ssl_ctx(server), headers={"Cookie": f"__Host-loadout={tok}"})
            return r0.status, r1.status, r1.headers["Content-Type"], await r1.read()
    assert run(go()) == (401, 200, "image/png", PNG_1PX)


def test_artwork_url_only_from_spotify_cdn(server):
    async def go():
        t = server.telemetry
        return [await t._fetch_art(u) for u in (
            "https://evil.example/a.jpg", "http://i.scdn.co/image/x", "https://i.scdn.co:8443/x",
            "https://i.scdn.co.evil.com/x", "file:///etc/passwd")]
    assert asyncio.run_coroutine_threadsafe(go(), server.loop).result(10) == [None] * 5


def test_artwork_cache_is_bounded(server):
    t = server.telemetry
    for i in range(10):
        t.store_art(PNG_1PX + bytes([i]))
    assert len(t.art) <= 4


# ------------------------------------------------------------------ disk / battery
def test_disk_battery_shape():
    d = disk_battery()
    assert 0 <= d["disk"] <= 100 and d["disk_free"] >= 0
    assert "bat" in d and "plug" in d


# ------------------------------------------------------------------ meetings
class _Store:
    def snapshot(self):
        return {"integrations": {"meetings": {"teams": True, "zoom": True}}}


def test_teams_messages_parsed_and_token_saved_privately(tmp_path):
    m = Meetings(_Store(), FakePlatform(), tmp_path, lambda: None)
    m.teams["connected"] = True
    assert m.teams_message(json.dumps({"tokenRefresh": "abc-123_XYZ.def",
                                       "meetingUpdate": {"meetingState": {"isInMeeting": True, "isMuted": True}}}))
    assert m.state() == {"app": "Teams", "muted": True}
    assert (tmp_path / "teams-token").read_text() == "abc-123_XYZ.def"
    if os.name == "posix":
        assert stat.S_IMODE(os.stat(tmp_path / "teams-token").st_mode) == 0o600
    # hostile / junk input is ignored
    assert not m.teams_message("x" * 70000)
    assert not m.teams_message("[1,2]")
    m.teams_message(json.dumps({"tokenRefresh": "bad token\n../../x"}))
    assert (tmp_path / "teams-token").read_text() == "abc-123_XYZ.def"


def test_meeting_priority_and_absence(tmp_path):
    m = Meetings(_Store(), FakePlatform(), tmp_path, lambda: None)
    assert m.state() is None
    m.zoom = "live"
    assert m.state() == {"app": "Zoom", "muted": False}
    m.teams.update(connected=True, **{"in": True, "muted": True})
    assert m.state()["app"] == "Teams"


def test_mic_key_drives_meeting_mute_not_system_mic(server):
    class FakeMeet:
        def __init__(self):
            self.st, self.calls = {"app": "Zoom", "muted": False}, []
        def state(self):
            return dict(self.st)
        async def set_muted(self, v):
            self.calls.append(v)
            self.st["muted"] = v
            return "Zoom"
        def teams_needs_pairing(self):
            return False
    fm = FakeMeet()
    real = server.meetings
    server.meetings = server.executor.meetings = fm
    try:
        msg = asyncio.run_coroutine_threadsafe(server.executor.press("mic", "t"), server.loop).result(10)
        assert fm.calls == [True] and msg.startswith("Zoom:")
        assert ("mic", True) not in server.fake.calls  # system input volume untouched
        st = server._state_msg()
        assert st["mtg"] == {"app": "Zoom", "muted": True} and st["tog"]["mic"] is True
    finally:
        server.meetings = server.executor.meetings = real


# ------------------------------------------------------------------ updates
def test_version_compare():
    assert updates.newer("v1.42", "1.41") and not updates.newer("v1.41", "1.41")
    assert not updates.newer("v1.9", "1.10") and updates.newer("v1.10", "1.9")
    assert not updates.newer("latest", "1.1") and not updates.newer("v2", "dev")


@pytest.mark.parametrize("url", ["http://github.com/x", "https://evil.com/x", "https://github.com.evil.com/x",
                                 "https://github.com:8443/x", "file:///etc/passwd"])
def test_updater_only_talks_to_github_over_https(url):
    with pytest.raises(updates.UpdateError):
        updates._check_url(url)


class _Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()


def _fake_open(release, files):
    def op(url, accept):
        updates._check_url(url)
        if url.startswith("https://api.github.com/"):
            return _Resp(json.dumps(release).encode())
        return _Resp(files[url])
    return op


def _release(zipname, sha_line):
    z = f"https://github.com/o/r/releases/download/v1.5/{zipname}"
    s = "https://github.com/o/r/releases/download/v1.5/SHA256SUMS"
    rel = {"tag_name": "v1.5", "html_url": "https://github.com/o/r/releases/tag/v1.5",
           "assets": [{"name": zipname, "browser_download_url": z, "size": 4},
                      {"name": "SHA256SUMS", "browser_download_url": s}]}
    return rel, z, s


def test_update_download_verified(tmp_path, monkeypatch):
    import hashlib
    name = updates.asset_name()
    rel, z, s = _release(name, "")
    files = {z: b"ZIP!", s: f"{hashlib.sha256(b'ZIP!').hexdigest()}  {name}\n".encode()}
    monkeypatch.setattr(updates, "_open", _fake_open(rel, files))
    info = updates.check("o/r", "1.4")
    assert info and info["version"] == "v1.5"
    assert updates.check("o/r", "1.5") is None
    out = updates.download(info, tmp_path)
    assert out.read_bytes() == b"ZIP!" and out.parent == tmp_path


def test_update_download_rejects_bad_hash(tmp_path, monkeypatch):
    name = updates.asset_name()
    rel, z, s = _release(name, "")
    files = {z: b"EVIL", s: f"{'0' * 64}  {name}\n".encode()}
    monkeypatch.setattr(updates, "_open", _fake_open(rel, files))
    info = updates.check("o/r", "1.4")
    with pytest.raises(updates.UpdateError):
        updates.download(info, tmp_path)
    assert list(tmp_path.iterdir()) == []  # partial file removed
