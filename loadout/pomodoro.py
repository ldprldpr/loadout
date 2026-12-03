"""Pomodoro timer. Runs on the PC so it keeps time while phones sleep, and all phones share one timer.

Phones only send commands (start / pause / skip / reset / more / set); durations are validated in config.
Times are kept with time.monotonic() so changing the PC clock can't skew the timer, and phones receive
"seconds left" rather than a wall-clock end time, so phone/PC clock differences don't matter either.
"""
from __future__ import annotations

import time
from typing import Any

PHASES = ("focus", "short", "long")


class Pomodoro:
    def __init__(self, settings: Any) -> None:
        self._settings = settings  # callable -> {"focus","short","long","rounds","auto"}
        self.phase = "focus"
        self.round = 1
        self.run = False
        self.end = 0.0
        self.left: float | None = None
        self.fresh = True  # this phase hasn't been started yet
        self._prev: tuple[str, int] | None = None

    # ------------------------------------------------------------------ helpers
    def cfg(self) -> dict[str, Any]:
        return self._settings()

    def length(self, phase: str | None = None) -> int:
        c = self.cfg()
        ph = phase or self.phase
        return 60 * int(c["focus"] if ph == "focus" else c["short"] if ph == "short" else c["long"])

    def left_now(self) -> float:
        if self.left is None:
            self.left = float(self.length())
        if self.run:
            return max(0.0, self.end - time.monotonic())
        return self.left

    def _advance(self) -> str:
        was = self.phase
        if was == "focus":
            self.phase = "long" if self.round % int(self.cfg()["rounds"]) == 0 else "short"
        else:
            self.round = 1 if was == "long" else self.round + 1
            self.phase = "focus"
        self.left = float(self.length())
        self.run = False
        self.fresh = True
        return was

    # ------------------------------------------------------------------ commands
    def start(self) -> None:
        if self.run:
            return
        self.left = self.left_now()
        if self.left <= 0:
            self.left = float(self.length())
        self.end = time.monotonic() + self.left
        self.run = True
        self.fresh = False

    def pause(self) -> None:
        if not self.run:
            return
        self.left = self.left_now()
        self.run = False

    def skip(self) -> None:
        self._prev = None
        self._advance()

    def reset(self) -> None:
        self.phase, self.round, self.run, self._prev = "focus", 1, False, None
        self.left = float(self.length())
        self.fresh = True

    def more(self, minutes: int = 5) -> None:
        """'+5 min' from the end-of-session prompt: go back to the phase that just ended."""
        if self._prev:
            self.phase, self.round = self._prev
        self._prev = None
        self.run = False
        self.left = float(60 * minutes)
        self.start()

    def settings_changed(self) -> None:
        if self.fresh and not self.run:  # never wipe a session that's running or paused mid-way
            self.left = float(self.length())

    # ------------------------------------------------------------------ clock
    def tick(self) -> dict[str, Any] | None:
        """Called every ~0.5 s by the server. Returns an event when a session finishes."""
        if not self.run or self.left_now() > 0:
            return None
        done_round = self.round
        self._prev = (self.phase, self.round)
        was = self._advance()
        ev = {"was": was, "phase": self.phase, "round": self.round, "done_round": done_round,
              "rounds": int(self.cfg()["rounds"]), "mins": self.length() // 60, "auto": bool(self.cfg()["auto"])}
        if self.cfg()["auto"]:
            self.start()
        return ev

    def snapshot(self) -> dict[str, Any]:
        c = self.cfg()
        return {"phase": self.phase, "round": self.round, "rounds": int(c["rounds"]), "run": self.run,
                "left": round(self.left_now(), 1), "total": self.length(),
                "cfg": {"focus": c["focus"], "short": c["short"], "long": c["long"], "rounds": c["rounds"],
                        "auto": bool(c["auto"])}}

    @staticmethod
    def notice(ev: dict[str, Any]) -> str:
        if ev["was"] == "focus":
            kind = "long break" if ev["phase"] == "long" else "break"
            return f"Focus {ev['done_round']} of {ev['rounds']} done. Time for a {ev['mins']}-minute {kind}."
        return f"Break over. Ready for focus {ev['round']} of {ev['rounds']}?"
