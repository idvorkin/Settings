#!/usr/bin/env -S PATH=/opt/homebrew/bin:/usr/local/bin:${PATH} uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Toggle Wispr Flow hands-free dictation.

Wispr has start and stop URLs but no toggle, so a state file remembers which
comes next. Karabiner runs this when the D06 Pro mouse is clicked (or the RK
keyboard's M3 key). Standard library only: it runs on every click, and each
import is startup time.

If Wispr stops on its own (silence timeout, Esc), the state goes stale and the
next click sends a harmless stop; the click after that starts again.

On a Mac whose Alfred has the Agent Send workflow, a start with a text field
focused just passes through to Wispr, and so does one where macOS won't say
what has focus (no Accessibility access). With nothing to type into, the click
captures what is in front (Edge's page, or which window to screenshot) and opens
mac/wispr_dialog.js for the dictation, set to send it with that. With an Agent
Send popup or any app's dialog on top, Wispr just starts. With the Wispr dialog
already open, the click brings that one back to the front and dictates into it:
there is only ever one.

Send goes to Larry through the Agent Send workflow's agent.py, as `w l p`
(page) or `w l ssa` (window) does, unless an executable ~/.config/wispr/send
(or $WISPR_SEND_HOOK) is there to send somewhere else:

    send name                                 prints who Send goes to
    send capture <bundle id> <text focus>     at click time: JSON to take this click, or nothing
    send run <message> <context>              sends; nonzero if it didn't

`capture` gets the front app and 1 if a text field has focus, else 0. Printing
a JSON object with "attached" (what the dialog says goes with the text) takes
the click: the dialog opens even over a text field, and that JSON comes back as
<context>. Printing nothing leaves the click to this script, which captures
Edge's page or the window to screenshot and sends <context> as
{"kind": "p" | "ssa", "window": <id or "">, "page": <Agent Send's arg or null>}.
The hook is machine-local, so a destination that must stay out of this repo
lives with its own code and is linked there.

Clicks are serialized by a lock, and a click within DEBOUNCE_MS of the last one
is dropped, so a double click or a bouncing switch can't start two dictations
or flip the state twice.

Every decision goes to ~/Library/Logs/wispr-hands-free.log; Agent Send keeps
its own in ~/Library/Logs/agent-send.log.
"""

# The shebang puts Homebrew on PATH itself: Karabiner and Hand Control run this
# with only /usr/bin:/bin:/usr/sbin:/sbin, where uv is not.

import json
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

CLICKED_MS = int(time.time() * 1000)
HERE = Path(__file__).resolve().parent
HOME = Path.home()
CACHE = HOME / ".cache"
STATE = (
    CACHE / "wispr-hands-free-on"
)  # holds "dialog" or "passthrough": what this dictation is for
DIALOG_LOCK = (
    CACHE / "wispr-hands-free-dialog.pid"
)  # "<osascript pid> <yabai space>" of the open dialog
CLICK_LOCK = (
    CACHE / "wispr-hands-free.lock"
)  # a directory: mkdir is the atomic test-and-set
LAST_CLICK = CACHE / "wispr-hands-free-last-click"  # ms of the last click handled
FOCUS_HELPER = CACHE / "wispr_focus"
NO_ACCESSIBILITY = 2  # the helper's exit when the app that ran us lacks Accessibility
AX_WARNED = CACHE / "wispr-hands-free-ax-warned"  # touched when Igor was last told
AX_WARN_EVERY_S = 24 * 60 * 60
LOG_FILE = HOME / "Library" / "Logs" / "wispr-hands-free.log"
ALFRED_WORKFLOWS = (
    HOME
    / "Library"
    / "Application Support"
    / "Alfred"
    / "Alfred.alfredpreferences"
    / "workflows"
)
DEBOUNCE_MS = 400
STALE_LOCK_S = 5
DIALOG_SUBROLES = {"AXDialog", "AXSystemDialog", "AXFloatingWindow"}
TEXT_ROLES = {"AXTextField", "AXTextArea", "AXComboBox"}
UNKNOWN_FOCUS = "unknown"  # nothing could tell us, which is not the same as "none"
EDGE = "com.microsoft.edgemac"
SEND_PREFIX = "Send to "
COPY = "Copy to Clipboard"

os.environ["PATH"] = (
    f"/opt/homebrew/bin:/usr/local/bin:{HOME}/.local/bin:{os.environ.get('PATH', '')}"
)


def send_hook() -> Path:
    return Path(
        os.environ.get("WISPR_SEND_HOOK") or HOME / ".config" / "wispr" / "send"
    )


def log(line: str) -> None:
    """Each line carries the ms since the click, to see where time goes."""
    stamp = time.strftime("%Y-%m-%d %H:%M:%S")
    with LOG_FILE.open("a") as f:
        f.write(
            f"{stamp} [{os.getpid()}] +{int(time.time() * 1000) - CLICKED_MS}ms {line}\n"
        )


def run(
    cmd: list[str], cwd: Path | None = None, env: dict[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    """Run quietly, stderr to the log. Never raises for a missing command."""
    with LOG_FILE.open("a") as err:
        try:
            return subprocess.run(
                cmd,
                cwd=cwd,
                env=env,
                stdout=subprocess.PIPE,
                stderr=err,
                text=True,
                check=False,
            )
        except OSError as e:
            err.write(f"{cmd[0]}: {e}\n")
            return subprocess.CompletedProcess(cmd, 127, "", "")


def run_logged(
    cmd: list[str], cwd: Path | None = None, env: dict[str, str] | None = None
) -> int:
    """Run with stdout and stderr both going to the log; the exit code."""
    with LOG_FILE.open("a") as out:
        try:
            return subprocess.run(
                cmd, cwd=cwd, env=env, stdout=out, stderr=out, check=False
            ).returncode
        except OSError as e:
            out.write(f"{cmd[0]}: {e}\n")
            return 127


def pbcopy(text: str) -> None:
    subprocess.run(["pbcopy"], input=text, text=True, check=False)


def notify(message: str) -> None:
    run(
        [
            "osascript",
            "-e",
            f'display notification {json.dumps(message)} with title "Wispr"',
        ]
    )


def open_url(url: str, wait: bool = True) -> None:
    if wait:
        run(["open", "-g", url])
    else:
        subprocess.Popen(
            ["open", "-g", url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
        )


# --- what is in front --------------------------------------------------------


def warn_no_accessibility() -> None:
    """Tell Igor, at most once a day, that toggles are slow until he grants Accessibility.

    macOS checks the app that launched us (Karabiner or Hand Control), not the helper.
    """
    if AX_WARNED.exists() and time.time() - AX_WARNED.stat().st_mtime < AX_WARN_EVERY_S:
        return
    AX_WARNED.touch()
    log("no Accessibility access; told Igor")
    notify(
        "No Accessibility access, so each toggle is ~250 ms slower. Allow the app that "
        "runs it (Karabiner-Elements or Hand Control) in System Settings › Privacy & "
        "Security › Accessibility."
    )


def front_state() -> tuple[str, str, str]:
    """(bundle id, focused element role, focused window subrole) of the front app.

    The compiled mac/wispr_focus.swift takes ~30 ms; System Events, the fallback
    when the helper can't build or has no Accessibility access, ~250 ms.
    """
    source = HERE / "wispr_focus.swift"
    stale = (
        not FOCUS_HELPER.exists()
        or source.stat().st_mtime > FOCUS_HELPER.stat().st_mtime
    )
    if (
        stale
        and run(["swiftc", "-O", str(source), "-o", str(FOCUS_HELPER)]).returncode == 0
    ):
        log(f"built {FOCUS_HELPER}")
    result = run([str(FOCUS_HELPER)])
    if result.returncode == NO_ACCESSIBILITY:
        warn_no_accessibility()
    if result.returncode != 0:
        log(
            f"focus helper failed (exit {result.returncode}, reason above if it gave one); asking System Events"
        )
        result = run(["osascript", "-e", SYSTEM_EVENTS_FRONT])
        parts = (result.stdout.strip().split("|") + ["", "", ""])[:3]
        # System Events fails silently without Accessibility too, so its "none"
        # doesn't mean there is nothing to type into.
        focus = UNKNOWN_FOCUS if parts[1] in ("", "none") else parts[1]
        return parts[0], focus, parts[2]
    parts = (result.stdout.strip().split("|") + ["", "", ""])[:3]
    return parts[0], parts[1], parts[2]


SYSTEM_EVENTS_FRONT = """tell application "System Events"
	set p to first process whose frontmost is true
	set b to bundle identifier of p
	set r to "none"
	set s to "none"
	try
		set r to role of (value of attribute "AXFocusedUIElement" of p)
	end try
	try
		set s to subrole of (value of attribute "AXFocusedWindow" of p)
	end try
	return b & "|" & r & "|" & s
end tell"""


def current_space() -> str:
    result = run(["yabai", "-m", "query", "--spaces", "--space"])
    try:
        return str(json.loads(result.stdout).get("index", ""))
    except ValueError:
        return ""


def front_window() -> dict:
    result = run(["yabai", "-m", "query", "--windows", "--window"])
    try:
        return json.loads(result.stdout)
    except ValueError:
        return {}


# --- the dialog lock ---------------------------------------------------------


def dialog_lock() -> tuple[int, str] | None:
    """(pid, space) of the open dialog, or None when there is none."""
    try:
        pid, _, space = DIALOG_LOCK.read_text().strip().partition(" ")
        os.kill(int(pid), 0)
    except (OSError, ValueError):
        return None
    return int(pid), space


def raise_dialog(pid: int) -> None:
    """Bring the open dialog to the front, so Wispr pastes into it."""
    run(
        [
            "osascript",
            "-e",
            f'tell application "System Events" to set frontmost of (first process whose unix id is {pid}) to true',
        ]
    )


# --- the click lock ----------------------------------------------------------


def take_click_lock() -> bool:
    """Take the click lock. One older than a few seconds is left over from a click that died."""
    try:
        CLICK_LOCK.mkdir()
        return True
    except FileExistsError:
        pass
    try:
        age = int(time.time() - CLICK_LOCK.stat().st_mtime)
    except FileNotFoundError:
        age = STALE_LOCK_S
    if age < STALE_LOCK_S:
        return False
    log(f"click: taking over a lock left {age}s ago")
    shutil.rmtree(CLICK_LOCK, ignore_errors=True)
    try:
        CLICK_LOCK.mkdir()
        return True
    except FileExistsError:
        return False


def release_click_lock() -> None:
    shutil.rmtree(CLICK_LOCK, ignore_errors=True)


# --- Agent Send --------------------------------------------------------------


def agent_send_dir() -> Path | None:
    """The Agent Send workflow's directory; None when Alfred doesn't have it."""
    for plist in sorted(ALFRED_WORKFLOWS.glob("*/info.plist")):
        try:
            if "com.idvorkin.agent-send" in plist.read_text(errors="ignore"):
                return plist.parent
        except OSError:
            continue
    return None


def blocked_reason(window_subrole: str) -> str:
    """Why nothing may open over what is in front, or ""."""
    if run(["pgrep", "-f", "ux.py center"]).returncode == 0:
        return "an Agent Send popup is up"
    if window_subrole in DIALOG_SUBROLES:
        return f"a dialog is on top ({window_subrole})"
    return ""


def skip_reason(focus_role: str) -> str:
    """Why to pass straight through to Wispr when the hook didn't take the click, or ""."""
    if not os.access(send_hook(), os.X_OK) and agent_send_dir() is None:
        return "no Agent Send workflow in Alfred"
    if focus_role in TEXT_ROLES:
        return f"a text field has focus ({focus_role})"
    if focus_role == UNKNOWN_FOCUS:
        return "can't tell what has focus (Accessibility is off for what ran this?)"
    return ""


def hook_capture(front_app: str, text_focused: bool) -> dict | None:
    """The hook's JSON when it takes this click, else None."""
    hook = send_hook()
    if not os.access(hook, os.X_OK):
        return None
    out = run([str(hook), "capture", front_app, "1" if text_focused else "0"]).stdout
    try:
        captured = json.loads(out) if out.strip() else None
    except ValueError:
        log(f"capture: hook printed something that isn't JSON: {out[:200]!r}")
        return None
    if not isinstance(captured, dict) or not isinstance(captured.get("attached"), str):
        return None
    log(f"capture: hook took it ({captured['attached']})")
    return captured


def capture_page() -> dict | None:
    """Edge's page as Agent Send's `l p` item arg, taken at click time."""
    directory = agent_send_dir()
    if directory is None:
        return None
    result = run(["./agent.py", "filter", "l p -"], cwd=directory)
    try:
        page = json.loads(json.loads(result.stdout)["items"][0]["arg"])
    except (ValueError, KeyError, IndexError, TypeError):
        page = None
    log(f"capture: page arg={json.dumps(page, separators=(',', ':')) if page else ''}")
    return page


# --- sending -----------------------------------------------------------------


def larry_arg(
    message: str, kind: str, window_id: str, page: dict | None
) -> dict | None:
    """Agent Send's run arg for the page (p) or a screenshot of the window (ssa).

    The ssa arg is built here as tree.py's _send_arg builds it, since the filter
    would ask yabai for the focused window after the dialog.
    """
    if kind == "p":
        return {**page, "message": message} if page else None
    if window_id:
        return {
            "do": "send",
            "key": "l",
            "kind": "ssa",
            "message": message,
            "window": int(window_id),
        }
    return None


def send_to_larry(message: str, kind: str, window_id: str, page: dict | None) -> bool:
    arg = larry_arg(message, kind, window_id, page)
    encoded = json.dumps(arg, separators=(",", ":")) if arg else ""
    log(f"send: kind={kind} window={window_id} arg={encoded}")
    directory = agent_send_dir()
    if not arg or directory is None:
        pbcopy(message)
        log("send: nothing captured to send with; copied to the clipboard instead")
        notify("Could not send to Larry; copied to the clipboard")
        return False
    # The Cockpit files a send as Igor only when its client starts with "Alfred".
    code = run_logged(
        ["./agent.py", "run", encoded],
        cwd=directory,
        env={**os.environ, "LARRY_CLIENT": "Alfred on Mac"},
    )
    log(f"send: agent.py run exited {code}")
    return code == 0


def send_name() -> str:
    """Who Send goes to: the hook's name for it, or Larry."""
    hook = send_hook()
    if os.access(hook, os.X_OK):
        name = run([str(hook), "name"]).stdout.strip()
        if name:
            return name
    return "Larry"


def send_dictation(message: str, context: dict) -> bool:
    """Send through the hook when there is one, else to Larry.

    A failed hook send leaves the text on the clipboard, so the dictation isn't lost.
    """
    hook = send_hook()
    if not os.access(hook, os.X_OK):
        return send_to_larry(
            message,
            context.get("kind", ""),
            context.get("window", ""),
            context.get("page"),
        )
    encoded = json.dumps(context, separators=(",", ":"))
    log(f"send: through {hook}, context={encoded[:300]}")
    code = run_logged([str(hook), "run", message, encoded])
    if code == 0:
        log("send: hook exited 0")
        return True
    log(f"send: hook exited {code}; copied to the clipboard")
    pbcopy(message)
    return False


# --- the dialog --------------------------------------------------------------


def parse_reply(reply: str) -> tuple[str, str]:
    """(button, text) from the dialog's output: the button, a newline, the text."""
    button, _, text = reply.rstrip("\n").partition("\n")
    return button, text.rstrip("\n")


def dictate_into_dialog(context: dict, attached: str) -> None:
    """Show the dialog and act on its button. `context` is what Send sends with;
    Edge's page, when that is it, is captured meanwhile."""
    capture = None
    if context.get("kind") == "p" and "page" not in context:
        capture = threading.Thread(target=lambda: context.update(page=capture_page()))
        capture.start()
    # The dialog gets the state file: a key pressed while Wispr still listens
    # stops Wispr and waits for its text, rather than leaving it listening.
    with LOG_FILE.open("a") as err:
        dialog = subprocess.Popen(
            [
                "osascript",
                "-l",
                "JavaScript",
                str(HERE / "wispr_dialog.js"),
                attached,
                str(CLICKED_MS),
                str(STATE),
                send_name(),
            ],
            stdout=subprocess.PIPE,
            stderr=err,
            text=True,
        )
    DIALOG_LOCK.write_text(f"{dialog.pid} {current_space()}\n")
    reply, _ = dialog.communicate()
    DIALOG_LOCK.unlink(missing_ok=True)
    if capture:
        capture.join()
    button, text = parse_reply(reply)
    log(f"dialog: button={button or 'Cancel'} chars={len(text.encode())}")
    if not text:
        return
    if button.startswith(SEND_PREFIX):
        send_dictation(text, context)
    elif button == COPY:
        pbcopy(text)


def in_background(work) -> None:
    """Run `work` in a detached child, so the dialog waiting on you never holds up Karabiner."""
    if os.fork() != 0:
        return
    os.setsid()
    devnull = os.open(os.devnull, os.O_RDWR)
    for fd in (0, 1, 2):
        os.dup2(devnull, fd)
    try:
        work()
    finally:
        os._exit(0)


# --- a click -----------------------------------------------------------------


def stop() -> None:
    mode = STATE.read_text().strip() if STATE.exists() else ""
    STATE.unlink(missing_ok=True)
    lock = dialog_lock()
    if mode == "dialog" and lock:
        # Wispr pastes where focus is when it stops. Make that the dialog, but
        # only on the space it opened on: elsewhere you are talking to something else.
        pid, dialog_space = lock
        space = current_space()
        if space == dialog_space:
            raise_dialog(pid)
            log(f"stop: brought the dialog to the front (space {space})")
        else:
            log(
                f"stop: dialog is on space {dialog_space}, you are on {space}: focus left alone"
            )
    log("stop")
    open_url("wispr-flow://stop-hands-free")


def start() -> None:
    # Wispr first, so dictation never waits on the checks below. The dialog, if
    # one opens, comes up after Wispr's own window and so ends up in front.
    open_url("wispr-flow://start-hands-free", wait=False)
    STATE.touch()
    lock = dialog_lock()
    if lock:
        STATE.write_text("dialog\n")
        raise_dialog(lock[0])
        log(
            "start: the Wispr dialog is already open: brought it to the front to dictate into"
        )
        return
    front_app, focus_role, window_subrole = front_state()
    reason = blocked_reason(window_subrole)
    captured = None if reason else hook_capture(front_app, focus_role in TEXT_ROLES)
    if not reason and not captured:
        reason = skip_reason(focus_role)
    STATE.write_text("passthrough\n" if reason else "dialog\n")
    log(
        f"start: app={front_app} focus={focus_role} window={window_subrole} -> {reason or 'dialog'}"
    )
    if reason:
        return
    if captured:
        release_click_lock()
        in_background(lambda: dictate_into_dialog(captured, captured["attached"]))
        return

    window = front_window()
    window_id = str(window.get("id", ""))
    if front_app == EDGE:
        kind, attached = "p", f"Edge page: {window.get('title', '')}"
    else:
        kind, attached = (
            "ssa",
            f"screenshot of {window.get('app', '')}: {window.get('title', '')}",
        )
        if not window_id:
            attached = "nothing: no front window to screenshot"
    log(f"capture: kind={kind} window={window_id} ({attached})")
    # After letting go of the click lock, so the next click is handled meanwhile.
    release_click_lock()
    in_background(
        lambda: dictate_into_dialog({"kind": kind, "window": window_id}, attached)
    )


def click() -> None:
    CACHE.mkdir(parents=True, exist_ok=True)
    LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    if not take_click_lock():
        log("click: ignored, another click is still being handled")
        return
    try:
        try:
            last = int(LAST_CLICK.read_text().strip())
        except (OSError, ValueError):
            last = 0
        since_last = CLICKED_MS - last
        if since_last < DEBOUNCE_MS:
            log(f"click: ignored, {since_last} ms after the last one")
            return
        LAST_CLICK.write_text(f"{CLICKED_MS}\n")
        log(f"click: state={STATE.read_text().strip() if STATE.exists() else 'off'}")
        if STATE.exists():
            stop()
        else:
            start()
    finally:
        release_click_lock()


if __name__ == "__main__":
    click()
    sys.exit(0)
