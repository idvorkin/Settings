#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["pytest"]
# ///
"""Tests for wispr_hands_free.py: the send hook, Larry's arg, the dialog's reply, the click lock."""

import importlib.util
import json
import os
import stat
import sys
import time
from pathlib import Path

import pytest

SPEC = importlib.util.spec_from_file_location(
    "wispr_hands_free", Path(__file__).with_name("wispr_hands_free.py")
)
assert SPEC and SPEC.loader
whf = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(whf)

PAGE = {
    "do": "send",
    "key": "l",
    "kind": "p",
    "page": {"title": "T", "url": "https://x", "selection": ""},
}


@pytest.fixture(autouse=True)
def sandbox(tmp_path, monkeypatch):
    """Every path the script writes points into tmp; no real hook unless a test makes one."""
    monkeypatch.setattr(whf, "LOG_FILE", tmp_path / "log")
    monkeypatch.setattr(whf, "CLICK_LOCK", tmp_path / "lock")
    monkeypatch.setattr(whf, "STATE", tmp_path / "state")
    monkeypatch.setattr(whf, "DIALOG_LOCK", tmp_path / "dialog.pid")
    monkeypatch.setenv("WISPR_SEND_HOOK", str(tmp_path / "no-hook"))
    copied: list[str] = []
    notified: list[str] = []
    monkeypatch.setattr(whf, "pbcopy", copied.append)
    monkeypatch.setattr(whf, "notify", notified.append)
    return {"tmp": tmp_path, "copied": copied, "notified": notified}


def make_hook(tmp: Path, body: str, monkeypatch, executable: bool = True) -> Path:
    hook = tmp / "send"
    hook.write_text(f"#!/bin/sh\n{body}\n")
    if executable:
        hook.chmod(hook.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("WISPR_SEND_HOOK", str(hook))
    return hook


# --- send_name ---------------------------------------------------------------


def test_send_name_is_larry_without_a_hook():
    assert whf.send_name() == "Larry"


def test_send_name_comes_from_the_hook(sandbox, monkeypatch):
    make_hook(sandbox["tmp"], '[ "$1" = name ] && echo Robin', monkeypatch)
    assert whf.send_name() == "Robin"


def test_send_name_ignores_a_hook_that_is_not_executable(sandbox, monkeypatch):
    make_hook(sandbox["tmp"], "echo Robin", monkeypatch, executable=False)
    assert whf.send_name() == "Larry"


def test_send_name_falls_back_to_larry_when_the_hook_names_nobody(sandbox, monkeypatch):
    make_hook(sandbox["tmp"], "exit 0", monkeypatch)
    assert whf.send_name() == "Larry"


# --- send_dictation ----------------------------------------------------------


def test_send_dictation_hands_everything_to_the_hook(sandbox, monkeypatch):
    out = sandbox["tmp"] / "argv"
    make_hook(
        sandbox["tmp"],
        f'for a in "$@"; do printf "%s\\n" "$a"; done > {out}',
        monkeypatch,
    )
    monkeypatch.setattr(whf, "send_to_larry", lambda *a: pytest.fail("went to Larry"))

    assert whf.send_dictation("hello there", "p", "", PAGE)

    run, message, kind, window, page = out.read_text().split("\n")[:5]
    assert (run, message, kind, window) == ("run", "hello there", "p", "")
    assert json.loads(page) == PAGE


def test_send_dictation_passes_the_window_for_a_screenshot(sandbox, monkeypatch):
    out = sandbox["tmp"] / "argv"
    make_hook(
        sandbox["tmp"], f'printf "%s|%s|%s|%s" "$2" "$3" "$4" "$5" > {out}', monkeypatch
    )
    assert whf.send_dictation("look", "ssa", "42", None)
    assert out.read_text() == "look|ssa|42|"


def test_a_failed_hook_send_leaves_the_text_on_the_clipboard(sandbox, monkeypatch):
    make_hook(sandbox["tmp"], "exit 3", monkeypatch)
    assert not whf.send_dictation("keep me", "ssa", "42", None)
    assert sandbox["copied"] == ["keep me"]


def test_send_dictation_goes_to_larry_without_a_hook(monkeypatch):
    calls = []
    monkeypatch.setattr(whf, "send_to_larry", lambda *a: calls.append(a) or True)
    assert whf.send_dictation("hi", "ssa", "7", None)
    assert calls == [("hi", "ssa", "7", None)]


# --- Larry -------------------------------------------------------------------


def test_larry_arg_for_a_page_carries_the_message():
    assert whf.larry_arg("m", "p", "", PAGE) == {**PAGE, "message": "m"}


def test_larry_arg_for_a_window_names_it_as_a_number():
    assert whf.larry_arg("m", "ssa", "42", None) == {
        "do": "send",
        "key": "l",
        "kind": "ssa",
        "message": "m",
        "window": 42,
    }


@pytest.mark.parametrize("kind,window,page", [("p", "", None), ("ssa", "", None)])
def test_larry_arg_is_none_with_nothing_captured(kind, window, page):
    assert whf.larry_arg("m", kind, window, page) is None


def test_send_to_larry_with_nothing_captured_copies_and_says_so(sandbox, monkeypatch):
    monkeypatch.setattr(whf, "agent_send_dir", lambda: sandbox["tmp"])
    assert not whf.send_to_larry("lost?", "ssa", "", None)
    assert sandbox["copied"] == ["lost?"]
    assert sandbox["notified"] == ["Could not send to Larry; copied to the clipboard"]


def test_send_to_larry_runs_agent_send_as_alfred(sandbox, monkeypatch):
    monkeypatch.setattr(whf, "agent_send_dir", lambda: sandbox["tmp"])
    calls = []
    monkeypatch.setattr(
        whf,
        "run_logged",
        lambda cmd, cwd=None, env=None: calls.append((cmd, cwd, env)) or 0,
    )

    assert whf.send_to_larry("m", "ssa", "42", None)

    ((cmd, cwd, env),) = calls
    assert cmd[:2] == ["./agent.py", "run"]
    assert json.loads(cmd[2])["window"] == 42
    assert cwd == sandbox["tmp"]
    assert env["LARRY_CLIENT"] == "Alfred on Mac"


# --- the dialog --------------------------------------------------------------


@pytest.mark.parametrize(
    "reply,expected",
    [
        ("Send to Robin\nhello\nworld\n", ("Send to Robin", "hello\nworld")),
        ("Copy to Clipboard\nx\n\n", ("Copy to Clipboard", "x")),
        ("", ("", "")),
    ],
)
def test_parse_reply(reply, expected):
    assert whf.parse_reply(reply) == expected


@pytest.fixture
def fake_dialog(sandbox, monkeypatch):
    """An osascript on PATH that prints whatever reply the test puts in $FAKE_REPLY, and records its argv."""
    bin_dir = sandbox["tmp"] / "bin"
    bin_dir.mkdir()
    fake = bin_dir / "osascript"
    fake.write_text(
        f'#!/bin/sh\nprintf "%s\\n" "$@" > {sandbox["tmp"]}/dialog-argv\nprintf "%b" "$FAKE_REPLY"\n'
    )
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ['PATH']}")
    monkeypatch.setattr(whf, "current_space", lambda: "3")
    sent = []
    monkeypatch.setattr(whf, "send_dictation", lambda *a: sent.append(a) or True)
    return sent


def test_the_dialog_says_who_it_sends_to(sandbox, monkeypatch, fake_dialog):
    make_hook(sandbox["tmp"], "echo Robin", monkeypatch)
    monkeypatch.setenv("FAKE_REPLY", "")
    whf.dictate_into_dialog("ssa", "42", "screenshot of X")
    assert (sandbox["tmp"] / "dialog-argv").read_text().split("\n")[-2] == "Robin"


def test_a_send_button_sends(monkeypatch, fake_dialog):
    monkeypatch.setenv("FAKE_REPLY", "Send to Robin\\nhi there\\n")
    whf.dictate_into_dialog("ssa", "42", "screenshot of X")
    assert fake_dialog == [("hi there", "ssa", "42", None)]


def test_copy_copies_and_does_not_send(sandbox, monkeypatch, fake_dialog):
    monkeypatch.setenv("FAKE_REPLY", "Copy to Clipboard\\nhi\\n")
    whf.dictate_into_dialog("ssa", "42", "screenshot of X")
    assert fake_dialog == []
    assert sandbox["copied"] == ["hi"]


def test_cancel_does_nothing(sandbox, monkeypatch, fake_dialog):
    monkeypatch.setenv("FAKE_REPLY", "")
    whf.dictate_into_dialog("ssa", "42", "screenshot of X")
    assert fake_dialog == [] and sandbox["copied"] == []
    assert not whf.DIALOG_LOCK.exists()


def test_a_page_send_carries_the_page_captured_meanwhile(monkeypatch, fake_dialog):
    monkeypatch.setattr(whf, "capture_page", lambda: PAGE)
    monkeypatch.setenv("FAKE_REPLY", "Send to Larry\\nabout this\\n")
    whf.dictate_into_dialog("p", "", "Edge page: T")
    assert fake_dialog == [("about this", "p", "", PAGE)]


# --- skip_reason -------------------------------------------------------------


@pytest.fixture
def agent_send(sandbox, monkeypatch):
    monkeypatch.setattr(whf, "agent_send_dir", lambda: sandbox["tmp"])
    monkeypatch.setattr(
        whf, "run", lambda cmd, **kw: whf.subprocess.CompletedProcess(cmd, 1, "", "")
    )


def test_skip_without_agent_send(monkeypatch):
    monkeypatch.setattr(whf, "agent_send_dir", lambda: None)
    assert (
        whf.skip_reason("none", "AXStandardWindow")
        == "no Agent Send workflow in Alfred"
    )


def test_skip_when_a_text_field_has_focus(agent_send):
    assert (
        whf.skip_reason("AXTextArea", "AXStandardWindow")
        == "a text field has focus (AXTextArea)"
    )


def test_skip_when_a_dialog_is_on_top(agent_send):
    assert whf.skip_reason("none", "AXDialog") == "a dialog is on top (AXDialog)"


def test_no_skip_with_nothing_to_type_into(agent_send):
    assert whf.skip_reason("AXGroup", "AXStandardWindow") == ""


# --- the click lock ----------------------------------------------------------


def test_the_click_lock_is_held_until_released():
    assert whf.take_click_lock()
    assert not whf.take_click_lock()
    whf.release_click_lock()
    assert whf.take_click_lock()


def test_a_stale_click_lock_is_taken_over():
    whf.CLICK_LOCK.mkdir()
    old = time.time() - 60
    os.utime(whf.CLICK_LOCK, (old, old))
    assert whf.take_click_lock()


# --- the Accessibility warning ----------------------------------------------


@pytest.fixture
def focus_helper(sandbox, monkeypatch):
    """A built helper that exits with `code`; System Events answers the fallback."""
    helper = sandbox["tmp"] / "wispr_focus"
    helper.write_text("")
    os.utime(helper, (time.time() + 60, time.time() + 60))  # newer than the source
    monkeypatch.setattr(whf, "FOCUS_HELPER", helper)
    monkeypatch.setattr(whf, "AX_WARNED", sandbox["tmp"] / "ax-warned")

    def answer(code: int) -> None:
        def run(cmd, *args, **kwargs):
            if cmd[0] == str(helper):
                return whf.subprocess.CompletedProcess(cmd, code, "", "")
            return whf.subprocess.CompletedProcess(cmd, 0, "app|AXTextField|none", "")

        monkeypatch.setattr(whf, "run", run)

    return answer


def test_no_accessibility_tells_igor_and_still_answers(sandbox, focus_helper):
    focus_helper(whf.NO_ACCESSIBILITY)
    assert whf.front_state() == ("app", "AXTextField", "none")
    assert len(sandbox["notified"]) == 1
    assert "Accessibility" in sandbox["notified"][0]


def test_no_accessibility_tells_igor_once_a_day(sandbox, focus_helper):
    focus_helper(whf.NO_ACCESSIBILITY)
    whf.front_state()
    whf.front_state()
    assert len(sandbox["notified"]) == 1
    day_ago = time.time() - whf.AX_WARN_EVERY_S - 1
    os.utime(whf.AX_WARNED, (day_ago, day_ago))
    whf.front_state()
    assert len(sandbox["notified"]) == 2


def test_other_helper_failures_say_nothing(sandbox, focus_helper):
    focus_helper(1)
    whf.front_state()
    assert sandbox["notified"] == []


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-v"]))
