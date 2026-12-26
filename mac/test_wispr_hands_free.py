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


def test_send_dictation_hands_the_context_to_the_hook(sandbox, monkeypatch):
    out = sandbox["tmp"] / "argv"
    make_hook(
        sandbox["tmp"],
        f'for a in "$@"; do printf "%s\\n" "$a"; done > {out}',
        monkeypatch,
    )
    monkeypatch.setattr(whf, "send_to_larry", lambda *a: pytest.fail("went to Larry"))
    context = {"kind": "p", "window": "", "page": PAGE}

    assert whf.send_dictation("hello there", context)

    run, message, sent = out.read_text().split("\n")[:3]
    assert (run, message) == ("run", "hello there")
    assert json.loads(sent) == context


def test_a_failed_hook_send_leaves_the_text_on_the_clipboard(sandbox, monkeypatch):
    make_hook(sandbox["tmp"], "exit 3", monkeypatch)
    assert not whf.send_dictation("keep me", {"kind": "ssa", "window": "42"})
    assert sandbox["copied"] == ["keep me"]


def test_send_dictation_goes_to_larry_without_a_hook(monkeypatch):
    calls = []
    monkeypatch.setattr(whf, "send_to_larry", lambda *a: calls.append(a) or True)
    assert whf.send_dictation("hi", {"kind": "ssa", "window": "7"})
    assert calls == [("hi", "ssa", "7", None)]


# --- hook_capture ------------------------------------------------------------


def test_capture_without_a_hook_is_none():
    assert whf.hook_capture("com.example.app", False) is None


def test_capture_passes_the_app_and_text_focus(sandbox, monkeypatch):
    out = sandbox["tmp"] / "argv"
    make_hook(sandbox["tmp"], f'echo "$1 $2 $3" > {out}', monkeypatch)
    whf.hook_capture("com.example.chat", True)
    assert out.read_text().strip() == "capture com.example.chat 1"


def test_a_hook_takes_the_click_with_json_naming_what_goes(sandbox, monkeypatch):
    make_hook(
        sandbox["tmp"],
        """echo '{"attached": "Chat: #general", "variables": {"x": "1"}}'""",
        monkeypatch,
    )
    assert whf.hook_capture("com.example.chat", True) == {
        "attached": "Chat: #general",
        "variables": {"x": "1"},
    }


@pytest.mark.parametrize("printed", ["", "not json", "[1, 2]", '{"no": "attached"}'])
def test_anything_else_leaves_the_click_alone(sandbox, monkeypatch, printed):
    make_hook(sandbox["tmp"], f"printf '%s' '{printed}'", monkeypatch)
    assert whf.hook_capture("com.example.app", False) is None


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
    whf.dictate_into_dialog({"kind": "ssa", "window": "42"}, "screenshot of X")
    assert (sandbox["tmp"] / "dialog-argv").read_text().split("\n")[-2] == "Robin"


def test_a_send_button_sends(monkeypatch, fake_dialog):
    monkeypatch.setenv("FAKE_REPLY", "Send to Robin\\nhi there\\n")
    whf.dictate_into_dialog({"kind": "ssa", "window": "42"}, "screenshot of X")
    assert fake_dialog == [("hi there", {"kind": "ssa", "window": "42"})]


def test_copy_copies_and_does_not_send(sandbox, monkeypatch, fake_dialog):
    monkeypatch.setenv("FAKE_REPLY", "Copy to Clipboard\\nhi\\n")
    whf.dictate_into_dialog({"kind": "ssa", "window": "42"}, "screenshot of X")
    assert fake_dialog == []
    assert sandbox["copied"] == ["hi"]


def test_cancel_does_nothing(sandbox, monkeypatch, fake_dialog):
    monkeypatch.setenv("FAKE_REPLY", "")
    whf.dictate_into_dialog({"kind": "ssa", "window": "42"}, "screenshot of X")
    assert fake_dialog == [] and sandbox["copied"] == []
    assert not whf.DIALOG_LOCK.exists()


def test_a_page_send_carries_the_page_captured_meanwhile(monkeypatch, fake_dialog):
    monkeypatch.setattr(whf, "capture_page", lambda: PAGE)
    monkeypatch.setenv("FAKE_REPLY", "Send to Larry\\nabout this\\n")
    whf.dictate_into_dialog({"kind": "p", "window": ""}, "Edge page: T")
    assert fake_dialog == [("about this", {"kind": "p", "window": "", "page": PAGE})]


def test_a_hook_capture_is_sent_as_it_came(monkeypatch, fake_dialog):
    monkeypatch.setattr(whf, "capture_page", lambda: pytest.fail("captured Edge"))
    captured = {"attached": "Chat: #general", "variables": {"x": "1"}}
    monkeypatch.setenv("FAKE_REPLY", "Send to Robin\\nabout this\\n")
    whf.dictate_into_dialog(captured, captured["attached"])
    assert fake_dialog == [("about this", captured)]


# --- skip and block ----------------------------------------------------------


@pytest.fixture
def agent_send(sandbox, monkeypatch):
    monkeypatch.setattr(whf, "agent_send_dir", lambda: sandbox["tmp"])
    monkeypatch.setattr(
        whf, "run", lambda cmd, **kw: whf.subprocess.CompletedProcess(cmd, 1, "", "")
    )


def test_skip_without_agent_send_or_a_hook(monkeypatch):
    monkeypatch.setattr(whf, "agent_send_dir", lambda: None)
    assert whf.skip_reason("none") == "no Agent Send workflow in Alfred"


def test_a_hook_is_enough_without_agent_send(sandbox, monkeypatch):
    monkeypatch.setattr(whf, "agent_send_dir", lambda: None)
    make_hook(sandbox["tmp"], "exit 0", monkeypatch)
    assert whf.skip_reason("none") == ""


def test_skip_when_a_text_field_has_focus(agent_send):
    assert whf.skip_reason("AXTextArea") == "a text field has focus (AXTextArea)"


def test_blocked_when_a_dialog_is_on_top(agent_send):
    assert whf.blocked_reason("AXDialog") == "a dialog is on top (AXDialog)"


def test_no_skip_with_nothing_to_type_into(agent_send):
    assert whf.skip_reason("AXGroup") == ""
    assert whf.blocked_reason("AXStandardWindow") == ""


# --- start -------------------------------------------------------------------


@pytest.fixture
def starting(sandbox, monkeypatch, agent_send):
    """start() with Wispr, yabai and the fork faked; returns what went to the background."""
    monkeypatch.setattr(whf, "open_url", lambda url, wait=True: None)
    monkeypatch.setattr(
        whf, "front_window", lambda: {"id": 9, "app": "App", "title": "T"}
    )
    background = []
    monkeypatch.setattr(whf, "in_background", background.append)
    monkeypatch.setattr(whf, "dictate_into_dialog", lambda *a: a)
    return background


def front(monkeypatch, app, focus):
    monkeypatch.setattr(whf, "front_state", lambda: (app, focus, "AXStandardWindow"))


def test_a_hook_that_takes_the_click_opens_the_dialog_over_a_text_field(
    sandbox, monkeypatch, starting
):
    front(monkeypatch, "com.example.chat", "AXTextArea")
    monkeypatch.setattr(
        whf, "hook_capture", lambda app, text: {"attached": f"{app} {text}"}
    )
    whf.start()
    assert whf.STATE.read_text().strip() == "dialog"
    (work,) = starting
    assert work() == ({"attached": "com.example.chat True"}, "com.example.chat True")


def test_a_text_field_passes_through_when_the_hook_leaves_it(monkeypatch, starting):
    front(monkeypatch, "com.example.term", "AXTextArea")
    monkeypatch.setattr(whf, "hook_capture", lambda app, text: None)
    whf.start()
    assert whf.STATE.read_text().strip() == "passthrough"
    assert starting == []


def test_without_a_hook_capture_it_screenshots_the_window(monkeypatch, starting):
    front(monkeypatch, "com.example.app", "AXGroup")
    monkeypatch.setattr(whf, "hook_capture", lambda app, text: None)
    whf.start()
    (work,) = starting
    assert work() == ({"kind": "ssa", "window": "9"}, "screenshot of App: T")


def test_a_dialog_on_top_is_never_covered_even_by_the_hook(monkeypatch, starting):
    monkeypatch.setattr(
        whf, "front_state", lambda: ("com.example.chat", "AXTextArea", "AXDialog")
    )
    monkeypatch.setattr(whf, "hook_capture", lambda *a: pytest.fail("asked the hook"))
    whf.start()
    assert whf.STATE.read_text().strip() == "passthrough"


# --- front_state -------------------------------------------------------------


@pytest.mark.parametrize(
    ("helper", "events", "expected"),
    [
        ((0, "term|AXTextArea|w"), "", ("term", "AXTextArea", "w")),
        ((0, "finder|none|w"), "", ("finder", "none", "w")),
        ((1, ""), "term|none|none", ("term", "unknown", "none")),
        ((1, ""), "term|AXTextArea|w", ("term", "AXTextArea", "w")),
        ((1, ""), "", ("", "unknown", "")),
    ],
)
def test_front_state_knows_none_from_unknown(
    sandbox, monkeypatch, helper, events, expected
):
    built = sandbox["tmp"] / "wispr_focus"
    built.touch()
    monkeypatch.setattr(whf, "FOCUS_HELPER", built)

    def run(cmd, *args, **kwargs):
        code, out = helper if cmd[0] == str(built) else (0, events)
        return whf.subprocess.CompletedProcess(cmd, code, out, "")

    monkeypatch.setattr(whf, "run", run)
    assert whf.front_state() == expected


def test_unknown_focus_passes_through(monkeypatch, starting):
    """Karabiner without Accessibility: iTerm must not get the Send dialog."""
    front(monkeypatch, "com.googlecode.iterm2", whf.UNKNOWN_FOCUS)
    monkeypatch.setattr(whf, "hook_capture", lambda app, text: None)
    whf.start()
    assert whf.STATE.read_text().strip() == "passthrough"
    assert starting == []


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
