#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["typer", "pydantic", "pyobjc-framework-Quartz; sys_platform == 'darwin'"]
# ///
"""
Keep the LG monitor at 60Hz.

The LG tells the Mac it can only do 4K at 30Hz, so macOS goes back to 30 when
the monitor wakes or reconnects. macOS does know the 60Hz modes, but keeps them
out of its public list and marks them "virtual". They can be read and set
through CADisplay, a private QuartzCore class: a macOS update may break this.
BetterDisplay did this job before.

`watch` runs from launchd (see `install`) and looks every few seconds. A lower
resolution picked on purpose is left alone: only 4K below 59Hz counts as a drop.

The public refresh rate (System Settings, CGDisplayModeGetRefreshRate) keeps
saying 30 after a fix. `status` shows the real one.
"""

import os
import plistlib
import re
import shutil
import subprocess
import sys
import time
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Annotated, Any

import typer
from pydantic import BaseModel

app = typer.Typer(
    no_args_is_help=True, pretty_exceptions_enable=False, add_completion=False
)

LG_VENDOR = 7789  # "GSM" in the monitor's EDID
WIDTH, HEIGHT = 3840, 2160
WANT_HZ = 59.94
MIN_HZ = 59
FORMAT = "YCbCr444_8bit range:limited"  # what 4K60 fits in over this HDMI link

POLL_SECONDS = 3
SETTLE_SECONDS = 4  # the monitor needs a moment to sync before a reading counts
MAX_TRIES = 3
BACKOFF_SECONDS = (
    300  # after MAX_TRIES, so a fix that fails can't blink the screen all day
)

LABEL = "com.idvorkin.lg-display"
PLIST = Path.home() / "Library/LaunchAgents" / f"{LABEL}.plist"
LOG = Path.home() / "Library/Logs/lg-display.log"


class Mode(BaseModel):
    width: int
    height: int
    hz: float
    format: str = ""

    def __str__(self) -> str:
        return f"{self.width}x{self.height} @ {self.hz:.2f}Hz"


class Display(ABC):
    """The LG monitor. The real one is LgDisplay; tests use a fake."""

    @abstractmethod
    def current(self) -> Mode | None:
        """What the cable carries now. None when the LG is off, asleep or unplugged."""

    @abstractmethod
    def modes(self) -> list[Mode]: ...

    @abstractmethod
    def set_link(self, mode: Mode) -> None:
        """Change what the cable carries, and leave the desktop size alone."""

    @abstractmethod
    def set_desktop(self, width: int, height: int) -> bool:
        """Change the desktop size. False when macOS doesn't offer it."""

    @abstractmethod
    def wait(self, seconds: float) -> None: ...


class LgDisplay(Display):
    def __init__(self) -> None:
        import objc
        import Quartz

        self.quartz: Any = Quartz
        self.ca_display: Any = objc.lookUpClass("CADisplay")

    def _id(self) -> int | None:
        _, ids, count = self.quartz.CGGetOnlineDisplayList(16, None, None)
        for display in ids[:count]:
            if self.quartz.CGDisplayVendorNumber(
                display
            ) == LG_VENDOR and not self.quartz.CGDisplayIsAsleep(display):
                return display
        return None

    def _display(self) -> Any | None:
        wanted = self._id()
        displays = self.ca_display.displays() if wanted else []
        for display in displays:
            display.update()  # without this a long-running process keeps its first reading
        return next((d for d in displays if d.displayId() == wanted), None)

    @staticmethod
    def _mode(raw: Any) -> Mode:
        text = re.search(r"fmt:([^>]*)>", str(raw))
        return Mode(
            width=raw.width(),
            height=raw.height(),
            hz=raw.refreshRate(),
            format=text[1] if text else "",
        )

    def current(self) -> Mode | None:
        display = self._display()
        mode = self._mode(display.currentMode()) if display else None
        return mode if mode and mode.width else None

    def modes(self) -> list[Mode]:
        display = self._display()
        return [self._mode(m) for m in display.availableModes()] if display else []

    def set_link(self, mode: Mode) -> None:
        display = self._display()
        raw = (
            next((m for m in display.availableModes() if self._mode(m) == mode), None)
            if display
            else None
        )
        if raw is not None:
            display.setCurrentMode_(raw)

    def set_desktop(self, width: int, height: int) -> bool:
        cg, display = self.quartz, self._id()
        if not display:
            return False
        fits = [
            m
            for m in cg.CGDisplayCopyAllDisplayModes(display, None)
            if (cg.CGDisplayModeGetPixelWidth(m), cg.CGDisplayModeGetPixelHeight(m))
            == (width, height)
        ]
        if not fits:
            return False
        best = max(fits, key=cg.CGDisplayModeGetRefreshRate)
        _, config = cg.CGBeginDisplayConfiguration(None)
        cg.CGConfigureDisplayWithDisplayMode(config, display, best, None)
        return (
            cg.CGCompleteDisplayConfiguration(config, cg.kCGConfigurePermanently) == 0
        )

    def wait(self, seconds: float) -> None:
        # A run loop, not sleep: a long-running process hears about display changes through it
        end = time.monotonic() + seconds
        while (left := end - time.monotonic()) > 0:
            self.quartz.CFRunLoopRunInMode(
                self.quartz.kCFRunLoopDefaultMode, left, False
            )
            time.sleep(0.05)


def dropped(mode: Mode | None) -> bool:
    return (
        mode is not None
        and (mode.width, mode.height) == (WIDTH, HEIGHT)
        and mode.hz < MIN_HZ
    )


def pick(modes: list[Mode], hz: float) -> Mode | None:
    fits = [
        m
        for m in modes
        if (m.width, m.height, m.format) == (WIDTH, HEIGHT, FORMAT)
        and abs(m.hz - hz) < 0.02
    ]
    return fits[0] if fits else None


def fix_drop(display: Display) -> str | None:
    """Put a dropped LG back. None when there was nothing to fix, else what happened."""
    before = display.current()
    if not dropped(before):
        return None
    target = pick(display.modes(), WANT_HZ)
    if target is None:
        return f"failed: {before}, and macOS doesn't offer 4K at {WANT_HZ}Hz"
    display.set_link(target)
    display.wait(SETTLE_SECONDS)
    after = display.current()
    if after is None:
        return f"failed: {before}, and the LG went away during the fix"
    return f"{'failed' if dropped(after) else 'fixed'}: {before} -> {after}"


class Watcher:
    """One look at a time, so that tests can step it."""

    def __init__(self, display: Display) -> None:
        self.display = display
        self.failures = 0

    def step(self) -> tuple[str | None, float]:
        """What to log, if anything, and how long to wait before the next look."""
        result = fix_drop(self.display)
        if result is None or result.startswith("fixed"):
            self.failures = 0
            return result, POLL_SECONDS
        self.failures += 1
        if self.failures < MAX_TRIES:
            return result, POLL_SECONDS
        return f"{result}; next try in {BACKOFF_SECONDS // 60} minutes", BACKOFF_SECONDS


def say(text: str) -> None:
    print(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {text}", flush=True)


def lg() -> Display:
    if sys.platform != "darwin":
        typer.echo("lg_display only works on a Mac")
        raise typer.Exit(1)
    return LgDisplay()


@app.command()
def status() -> None:
    """Show the real refresh rate, whether the watcher runs, and its last fixes."""
    typer.echo(f"LG: {lg().current() or 'off, asleep or not connected'}")
    loaded = (
        subprocess.run(
            ["launchctl", "list", LABEL], check=False, capture_output=True
        ).returncode
        == 0
    )
    typer.echo(f"watcher: {'running' if loaded else 'not installed'}")
    if LOG.exists():
        typer.echo("\n".join(LOG.read_text().splitlines()[-8:]))


@app.command()
def fix() -> None:
    """Put the LG back to 60Hz if it has dropped."""
    display = lg()
    result = fix_drop(display) or f"nothing to fix: {display.current() or 'no LG'}"
    typer.echo(result)
    if result.startswith("failed"):
        raise typer.Exit(1)


@app.command(name="set")
def set_size(
    size: Annotated[
        str, typer.Argument(help="For example 3840x2160, 2560x1440 or 1920x1080")
    ],
) -> None:
    """Change the desktop size, at the best refresh rate there is."""
    parts = re.fullmatch(r"(\d+)x(\d+)", size)
    if not parts:
        raise typer.BadParameter("use WIDTHxHEIGHT, for example 2560x1440")
    display = lg()
    if not display.set_desktop(int(parts[1]), int(parts[2])):
        typer.echo(f"macOS doesn't offer {size} on the LG")
        raise typer.Exit(1)
    display.wait(SETTLE_SECONDS)
    fix_drop(display)
    typer.echo(str(display.current()))


@app.command()
def drop() -> None:
    """Drop to 30Hz on purpose, to see the watcher fix it. The screen blinks."""
    display = lg()
    mode = pick(display.modes(), 30)
    if mode is None:
        typer.echo("no 30Hz mode on offer")
        raise typer.Exit(1)
    display.set_link(mode)
    display.wait(1)
    typer.echo(f"now {display.current()}")


@app.command()
def watch() -> None:
    """Look every few seconds and fix a drop. This is what launchd runs."""
    display = lg()
    watcher = Watcher(display)
    say(f"watching: {display.current() or 'no LG'}")
    while True:
        message, pause = watcher.step()
        if message:
            say(message)
        display.wait(pause)


@app.command()
def install() -> None:
    """Start the watcher now and at every login."""
    uv = shutil.which("uv")
    if not uv:
        typer.echo("uv not found")
        raise typer.Exit(1)
    uninstall()
    PLIST.parent.mkdir(parents=True, exist_ok=True)
    LOG.parent.mkdir(parents=True, exist_ok=True)
    job = {
        "Label": LABEL,
        "ProgramArguments": [
            uv,
            "run",
            "--script",
            str(Path(__file__).resolve()),
            "watch",
        ],
        "RunAtLoad": True,
        "KeepAlive": True,
        "ThrottleInterval": 30,
        "StandardOutPath": str(LOG),
        "StandardErrorPath": str(LOG),
    }
    PLIST.write_bytes(plistlib.dumps(job))
    subprocess.run(
        ["launchctl", "bootstrap", f"gui/{os.getuid()}", str(PLIST)], check=True
    )
    typer.echo(f"Installed {LABEL} (log: {LOG})")


@app.command()
def uninstall() -> None:
    """Stop the watcher and take it out of login."""
    subprocess.run(
        ["launchctl", "bootout", f"gui/{os.getuid()}/{LABEL}"],
        check=False,
        capture_output=True,
    )
    PLIST.unlink(missing_ok=True)


if __name__ == "__main__":
    app()
