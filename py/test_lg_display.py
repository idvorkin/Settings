#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["typer", "pydantic", "pytest"]
# ///
"""Tests for lg_display.py"""

import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner

sys.path.insert(0, str(Path(__file__).parent))
import lg_display
from lg_display import (
    BACKOFF_SECONDS,
    FORMAT,
    POLL_SECONDS,
    Display,
    Mode,
    Watcher,
    fix_drop,
)


def uhd(hz: float, fmt: str = FORMAT) -> Mode:
    return Mode(width=3840, height=2160, hz=hz, format=fmt)


class FakeDisplay(Display):
    def __init__(
        self, now: Mode | None, offered: list[Mode] | None = None, stuck: bool = False
    ):
        self.now = now
        self.offered = (
            offered
            if offered is not None
            else [uhd(59.94, "RGB_8bit range:full"), uhd(59.94), uhd(30)]
        )
        self.stuck = stuck
        self.links: list[Mode] = []

    def current(self) -> Mode | None:
        return self.now

    def modes(self) -> list[Mode]:
        return self.offered

    def set_link(self, mode: Mode) -> None:
        self.links.append(mode)
        if not self.stuck:
            self.now = mode

    def set_desktop(self, width: int, height: int) -> bool:
        if (width, height) == (3840, 2160):
            self.now = uhd(30)  # what macOS does by itself
            return True
        self.now = Mode(width=width, height=height, hz=60)
        return width == 2560

    def wait(self, seconds: float) -> None:
        pass


def test_a_drop_is_fixed_in_the_format_that_fits_the_cable():
    display = FakeDisplay(uhd(30))
    assert fix_drop(display) == "fixed: 3840x2160 @ 30.00Hz -> 3840x2160 @ 59.94Hz"
    assert display.links == [uhd(59.94)]


@pytest.mark.parametrize(
    "now", [uhd(59.94), uhd(60), Mode(width=2560, height=1440, hz=30), None]
)
def test_nothing_else_is_touched(now: Mode | None):
    display = FakeDisplay(now)
    assert fix_drop(display) is None
    assert display.links == []


def test_a_missing_mode_is_reported_without_a_blink():
    display = FakeDisplay(uhd(30), offered=[uhd(30)])
    assert (fix_drop(display) or "").startswith("failed")
    assert display.links == []


def test_the_watcher_stops_blinking_a_screen_it_cannot_fix_and_recovers():
    display = FakeDisplay(uhd(30), stuck=True)
    watcher = Watcher(display)
    assert [watcher.step()[1] for _ in range(4)] == [
        POLL_SECONDS,
        POLL_SECONDS,
        BACKOFF_SECONDS,
        BACKOFF_SECONDS,
    ]
    display.stuck = False
    message, pause = watcher.step()
    assert message and message.startswith("fixed") and pause == POLL_SECONDS
    assert watcher.step() == (None, POLL_SECONDS)


@pytest.mark.parametrize(
    ("args", "code", "says"),
    [
        (["fix"], 0, "fixed"),
        (["set", "3840x2160"], 0, "59.94Hz"),
        (["set", "2560x1440"], 0, "2560x1440 @ 60.00Hz"),
        (["set", "123x456"], 1, "doesn't offer"),
        (["set", "big"], 2, ""),
    ],
)
def test_commands(
    monkeypatch: pytest.MonkeyPatch, args: list[str], code: int, says: str
):
    display = FakeDisplay(uhd(30))
    monkeypatch.setattr(lg_display, "lg", lambda: display)
    result = CliRunner().invoke(lg_display.app, args)
    assert result.exit_code == code
    assert says in result.output


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-v"]))
