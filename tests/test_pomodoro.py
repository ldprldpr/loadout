"""Pomodoro timer logic (runs on the PC) and its server commands."""
from __future__ import annotations

import asyncio
import json
import time

import aiohttp
import pytest

from conftest import base, pair, recv_until, run, ws_connect
from loadout.config import ConfigError, validate_pomodoro
from loadout.pomodoro import Pomodoro

CFG = {"focus": 25, "short": 5, "long": 15, "rounds": 2, "auto": False}


def mk(**over):
    c = dict(CFG, **over)
    return Pomodoro(lambda: c), c


def finish(p):
    p.end = time.monotonic() - 1
    return p.tick()


def test_start_pause_keeps_remaining_time():
    p, _ = mk()
    assert p.left_now() == 25 * 60
    p.start()
    p.end -= 60  # pretend a minute passed
    p.pause()
    assert 24 * 60 - 2 <= p.left_now() <= 24 * 60
    assert p.snapshot()["run"] is False


def test_cycle_focus_short_focus_long_then_reset_round():
    p, _ = mk()
    p.start()
    ev = finish(p)
    assert ev["was"] == "focus" and ev["phase"] == "short" and ev["done_round"] == 1 and ev["mins"] == 5
    p.start()
    ev = finish(p)
    assert ev["phase"] == "focus" and ev["round"] == 2
    p.start()
    ev = finish(p)
    assert ev["phase"] == "long" and ev["mins"] == 15  # rounds=2 -> long break after focus 2
    p.start()
    ev = finish(p)
    assert ev["phase"] == "focus" and ev["round"] == 1


def test_plus_five_returns_to_finished_phase():
    p, _ = mk()
    p.start()
    finish(p)
    p.more()
    assert p.phase == "focus" and p.run and 299 <= p.left_now() <= 300


def test_auto_start_next():
    p, _ = mk(auto=True)
    p.start()
    ev = finish(p)
    assert ev["auto"] and p.run and p.phase == "short"


def test_settings_change_never_wipes_a_paused_session():
    p, c = mk()
    p.start()
    p.end -= 600
    p.pause()
    left = p.left_now()
    c["focus"] = 50
    p.settings_changed()
    assert p.left_now() == left
    p.reset()
    c["focus"] = 45
    p.settings_changed()
    assert p.left_now() == 45 * 60


@pytest.mark.parametrize("bad", [{"focus": 0}, {"focus": 999}, {"short": "5"}, {"rounds": 1}, {"focus": True}, "x"])
def test_invalid_settings_rejected(bad):
    with pytest.raises(ConfigError):
        validate_pomodoro(bad)


def test_server_commands_and_done_event(server):
    async def go():
        async with aiohttp.ClientSession() as s:
            tok = await pair(server, s)
            ws = await ws_connect(server, s, tok)
            await ws.send_json({"t": "pomo", "cmd": "start"})
            st = await recv_until(ws, lambda d: d.get("t") == "state" and d["pomo"]["run"])
            assert st["pomo"]["phase"] == "focus"
            # bad settings are refused and not saved
            await ws.send_json({"t": "pomo", "cmd": "set", "cfg": {"focus": 0}})
            m = await recv_until(ws, lambda d: d.get("t") == "toast")
            assert m["warn"] and "Not saved" in m["m"]
            await ws.send_json({"t": "pomo", "cmd": "rm -rf"})  # unknown command ignored
            # finish the session: every phone gets pomo_done, the PC gets a notice
            server.loop.call_soon_threadsafe(setattr, server.pomo, "end", time.monotonic() - 1)
            ev = await recv_until(ws, lambda d: d.get("t") == "pomo_done")
            assert ev["was"] == "focus" and ev["phase"] == "short"
            assert "Time for a 5-minute break" in server.notices.get(timeout=2)
            await ws.send_json({"t": "pomo", "cmd": "set", "cfg": {"focus": 50, "short": 10, "long": 20,
                                                                   "rounds": 3, "auto": True}})
            await recv_until(ws, lambda d: d.get("t") == "state" and d["pomo"]["cfg"]["focus"] == 50)
            assert json.loads((server.dir / "config.json").read_text())["pomodoro"]["focus"] == 50
            await ws.close()
    run(go())
