"""macOS media routing (logic only; runs anywhere by faking osascript and the event-post check)."""
from __future__ import annotations

import subprocess

import pytest

from loadout.platforms import macos


class Rec:
    def __init__(self, out="ok", rc=0):
        self.calls, self.out, self.rc = [], out, rc

    def __call__(self, argv, timeout=10, stdin=None, max_out=0):
        self.calls.append(argv[-1])
        return subprocess.CompletedProcess(argv, self.rc, self.out, "")


@pytest.fixture()
def mac(monkeypatch):
    p = macos.MacPlatform()
    rec = Rec()
    monkeypatch.setattr(macos, "run", rec)
    keys = []
    monkeypatch.setattr(macos, "_on_main", lambda fn, timeout=3: keys.append(fn) or True)
    monkeypatch.setattr(macos, "_can_post_events", lambda prompt=False: True)
    return p, rec, keys


def test_spotify_controlled_directly(mac):
    p, rec, keys = mac
    p._np_app = "Spotify"
    p._media_sync("play_pause", None)
    assert 'tell application "Spotify" to playpause' in rec.calls[0] and not keys


def test_music_next(mac):
    p, rec, keys = mac
    p._np_app = "Music"
    p._media_sync("next", None)
    assert 'tell application "Music" to next track' in rec.calls[0] and not keys


def test_browser_uses_media_key(mac):
    p, rec, keys = mac
    p._np_app = "Google Chrome"
    p._media_sync("play_pause", None)
    assert rec.calls == [] and len(keys) == 1


def test_volume_without_key_events(mac):
    p, rec, keys = mac
    p._media_sync("volume_up", None)
    assert "set volume output volume" in rec.calls[0] and not keys


def test_missing_accessibility_is_reported(mac, monkeypatch):
    p, rec, keys = mac
    monkeypatch.setattr(macos, "_can_post_events", lambda prompt=False: False)
    p._np_app = "Safari"
    with pytest.raises(PermissionError, match="Accessibility"):
        p._media_sync("play_pause", None)


def test_unknown_player_falls_back_to_running_app_then_key(mac):
    p, rec, keys = mac
    rec.out = "no"  # neither Spotify nor Music running
    p._np_app = ""
    p._media_sync("previous", None)
    assert len(rec.calls) == 2 and len(keys) == 1
