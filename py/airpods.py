#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["typer"]
# ///
"""airpods - read and set the AirPods listening mode from the command line.

macOS exposes the mode as a Core Audio property on the AirPods' audio device:
'lstm' (1 off, 2 noise cancellation, 3 transparency, 4 adaptive), with 'lsms' a
bitmask of the modes this pair offers (bit 1 << (mode - 1)). It's writable from a
normal process: no private framework, entitlement or SIP change. In-ear state is
'iesb' (left, right). Battery comes from `system_profiler SPBluetoothDataType`.

    airpods                 # status
    airpods mode and        # off | and | transparency | adaptive
    airpods toggle          # noise cancellation <-> transparency
"""

import ctypes
import json
import subprocess
import time
from abc import ABC, abstractmethod

import typer

app = typer.Typer(
    no_args_is_help=False, pretty_exceptions_enable=False, add_completion=False
)

MODES = {"off": 1, "anc": 2, "transparency": 3, "adaptive": 4}
MODE_NAMES = {1: "off", 2: "noise cancellation", 3: "transparency", 4: "adaptive"}


def fourcc(code: str) -> int:
    return int.from_bytes(code.encode(), "big")


def offered(mask: int) -> list[int]:
    return [m for m in MODE_NAMES if mask & (1 << (m - 1))]


class Audio(ABC):
    """Core Audio access, so tests can swap in a fake."""

    @abstractmethod
    def devices(self) -> list[int]: ...

    @abstractmethod
    def has(self, device: int, key: str) -> bool: ...

    @abstractmethod
    def get(self, device: int, key: str) -> list[int]: ...

    @abstractmethod
    def set(self, device: int, key: str, value: int) -> None: ...


class _Address(ctypes.Structure):
    _fields_ = [
        ("selector", ctypes.c_uint32),
        ("scope", ctypes.c_uint32),
        ("element", ctypes.c_uint32),
    ]


class CoreAudio(Audio):
    SYSTEM_OBJECT = 1

    def __init__(self) -> None:
        self.ca = ctypes.CDLL(
            "/System/Library/Frameworks/CoreAudio.framework/CoreAudio"
        )
        self.ca.AudioObjectHasProperty.restype = ctypes.c_uint8

    def _addr(self, key: str) -> _Address:
        return _Address(fourcc(key), fourcc("glob"), 0)

    def _read(self, obj: int, key: str) -> list[int]:
        addr, size = self._addr(key), ctypes.c_uint32(0)
        if self.ca.AudioObjectGetPropertyDataSize(
            obj, ctypes.byref(addr), 0, None, ctypes.byref(size)
        ):
            raise RuntimeError(f"can't size {key}")
        buf = (ctypes.c_uint32 * max(1, size.value // 4))()
        if self.ca.AudioObjectGetPropertyData(
            obj, ctypes.byref(addr), 0, None, ctypes.byref(size), buf
        ):
            raise RuntimeError(f"can't read {key}")
        return list(buf)

    def devices(self) -> list[int]:
        return self._read(self.SYSTEM_OBJECT, "dev#")

    def has(self, device: int, key: str) -> bool:
        return bool(
            self.ca.AudioObjectHasProperty(device, ctypes.byref(self._addr(key)))
        )

    def get(self, device: int, key: str) -> list[int]:
        return self._read(device, key)

    def set(self, device: int, key: str, value: int) -> None:
        val = ctypes.c_uint32(value)
        err = self.ca.AudioObjectSetPropertyData(
            device, ctypes.byref(self._addr(key)), 0, None, 4, ctypes.byref(val)
        )
        if err:
            raise RuntimeError(f"setting {key} failed (OSStatus {err})")


def find_airpods(audio: Audio) -> int:
    for device in audio.devices():
        if audio.has(device, "lstm"):
            return device
    raise typer.Exit(
        _fail("No AirPods connected (no audio device has a listening mode).")
    )


def _fail(message: str) -> int:
    typer.echo(message, err=True)
    return 1


def battery() -> dict[str, str]:
    """Left/right/case battery for the connected AirPods; empty if unreadable."""
    try:
        out = subprocess.run(
            ["system_profiler", "SPBluetoothDataType", "-json"],
            capture_output=True,
            text=True,
            timeout=10,
        ).stdout
        connected = json.loads(out)["SPBluetoothDataType"][0].get(
            "device_connected", []
        )
    except (subprocess.SubprocessError, ValueError, KeyError, IndexError):
        return {}
    for entry in connected:
        for name, info in entry.items():
            if "airpods" in name.lower():
                return {
                    part: info[f"device_batteryLevel{part.title()}"]
                    for part in ("left", "right", "case")
                    if f"device_batteryLevel{part.title()}" in info
                }
    return {}


def set_mode(audio: Audio, device: int, mode: int) -> int:
    """Set the mode and return what the AirPods report after it settles."""
    if mode not in offered(audio.get(device, "lsms")[0]):
        names = ", ".join(MODE_NAMES[m] for m in offered(audio.get(device, "lsms")[0]))
        raise typer.Exit(
            _fail(
                f"{MODE_NAMES[mode]} isn't offered by these AirPods (offered: {names})."
            )
        )
    audio.set(device, "lstm", mode)
    for _ in range(20):
        now = audio.get(device, "lstm")[0]
        if now == mode:
            return now
        time.sleep(0.1)
    return now


def _audio() -> Audio:
    return CoreAudio()


@app.callback(invoke_without_command=True)
def status(ctx: typer.Context) -> None:
    """Show the listening mode, the modes offered, in-ear state and battery."""
    if ctx.invoked_subcommand:
        return
    audio = _audio()
    device = find_airpods(audio)
    mode = audio.get(device, "lstm")[0]
    typer.echo(f"Mode:    {MODE_NAMES.get(mode, f'unknown ({mode})')}")
    typer.echo(
        f"Offered: {', '.join(MODE_NAMES[m] for m in offered(audio.get(device, 'lsms')[0]))}"
    )
    if audio.has(device, "iesb"):
        left, right = (audio.get(device, "iesb") + [0, 0])[:2]
        typer.echo(
            f"In ear:  left {'yes' if left else 'no'}, right {'yes' if right else 'no'}"
        )
    if levels := battery():
        typer.echo(
            "Battery: " + ", ".join(f"{part} {pct}" for part, pct in levels.items())
        )


@app.command()
def mode(
    name: str = typer.Argument(..., help="off | and | transparency | adaptive"),
) -> None:
    """Set the listening mode."""
    if name not in MODES:
        raise typer.Exit(
            _fail(f"Unknown mode {name!r}; use one of: {', '.join(MODES)}.")
        )
    audio = _audio()
    device = find_airpods(audio)
    now = set_mode(audio, device, MODES[name])
    if now != MODES[name]:
        raise typer.Exit(
            _fail(
                f"Asked for {MODE_NAMES[MODES[name]]}, AirPods report {MODE_NAMES.get(now, now)}."
            )
        )
    typer.echo(f"Mode: {MODE_NAMES[now]}")


@app.command()
def toggle() -> None:
    """Flip between noise cancellation and transparency."""
    audio = _audio()
    device = find_airpods(audio)
    target = (
        MODES["transparency"]
        if audio.get(device, "lstm")[0] == MODES["anc"]
        else MODES["anc"]
    )
    now = set_mode(audio, device, target)
    if now != target:
        raise typer.Exit(
            _fail(
                f"Asked for {MODE_NAMES[target]}, AirPods report {MODE_NAMES.get(now, now)}."
            )
        )
    typer.echo(f"Mode: {MODE_NAMES[now]}")


if __name__ == "__main__":
    app()
