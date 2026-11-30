#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["pytest", "typer"]
# ///
"""Tests for airpods. Run directly: ./test_airpods.py"""

import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner

sys.path.insert(0, str(Path(__file__).parent))

import airpods  # noqa: E402

runner = CliRunner()


class FakeAudio(airpods.Audio):
    def __init__(
        self, props: dict[int, dict[str, list[int]]], sticky: bool = True
    ) -> None:
        self.props, self.sticky, self.writes = props, sticky, []

    def devices(self) -> list[int]:
        return list(self.props)

    def has(self, device: int, key: str) -> bool:
        return key in self.props[device]

    def get(self, device: int, key: str) -> list[int]:
        return self.props[device][key]

    def set(self, device: int, key: str, value: int) -> None:
        self.writes.append((device, key, value))
        if self.sticky:
            self.props[device][key] = [value]


def airpods_device(mode: int = 2, mask: int = 7) -> dict[int, dict[str, list[int]]]:
    # device 112 is the AirPods' input side (no lstm), 106 the output side, as on the real Mac
    return {
        112: {"iesb": [1, 1]},
        106: {"lstm": [mode], "lsms": [mask], "iesb": [1, 0]},
    }


@pytest.fixture
def fake(monkeypatch):
    def install(audio):
        monkeypatch.setattr(airpods, "_audio", lambda: audio)
        monkeypatch.setattr(
            airpods, "battery", lambda: {"left": "85%", "right": "84%", "case": "72%"}
        )
        monkeypatch.setattr(airpods.time, "sleep", lambda _: None)
        return audio

    return install


def test_fourcc_is_big_endian_ascii():
    assert airpods.fourcc("lstm") == 0x6C73746D


def test_offered_reads_mask_bits():
    assert airpods.offered(7) == [1, 2, 3]
    assert airpods.offered(15) == [1, 2, 3, 4]


def test_status_shows_mode_offered_in_ear_and_battery(fake):
    fake(FakeAudio(airpods_device()))
    out = runner.invoke(airpods.app, []).output
    assert "Mode:    noise cancellation" in out
    assert "Offered: off, noise cancellation, transparency" in out
    assert "left yes, right no" in out
    assert "left 85%, right 84%, case 72%" in out


def test_mode_sets_the_output_device(fake):
    audio = fake(FakeAudio(airpods_device()))
    result = runner.invoke(airpods.app, ["mode", "transparency"])
    assert result.exit_code == 0, result.output
    assert audio.writes == [(106, "lstm", 3)]
    assert "Mode: transparency" in result.output


def test_mode_refuses_one_not_offered(fake):
    audio = fake(FakeAudio(airpods_device(mask=7)))
    result = runner.invoke(airpods.app, ["mode", "adaptive"])
    assert result.exit_code == 1
    assert audio.writes == []
    assert "isn't offered" in result.output


def test_mode_rejects_unknown_name(fake):
    fake(FakeAudio(airpods_device()))
    assert runner.invoke(airpods.app, ["mode", "loud"]).exit_code == 1


def test_mode_fails_loudly_when_it_does_not_take(fake):
    fake(FakeAudio(airpods_device(), sticky=False))
    result = runner.invoke(airpods.app, ["mode", "transparency"])
    assert result.exit_code == 1
    assert "report noise cancellation" in result.output


@pytest.mark.parametrize(("start", "end"), [(2, 3), (3, 2), (1, 2)])
def test_toggle_flips_anc_and_transparency(fake, start, end):
    audio = fake(FakeAudio(airpods_device(mode=start)))
    assert runner.invoke(airpods.app, ["toggle"]).exit_code == 0
    assert audio.writes == [(106, "lstm", end)]


def test_no_airpods_is_an_error(fake):
    fake(FakeAudio({5: {"iesb": [0, 0]}}))
    result = runner.invoke(airpods.app, [])
    assert result.exit_code == 1
    assert "No AirPods" in result.output


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-v"]))
