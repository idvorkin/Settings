#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["typer", "rich", "pydantic"]
# ///
"""
Clone Igor's active repos into ~/gits, update them, and run their install steps.

Cloning uses `gh repo clone`, so private repos need `gh auth login` first.
An existing checkout is updated with `git pull --ff-only`; a dirty or diverged
one is left as it is and reported. Install steps are shell commands run inside
the checkout; they run after a clone, when the pull moved HEAD, or when the
repo's marker (what the install leaves behind) is missing.
"""

import argparse
import json
import os
import plistlib
import re
import shlex
import subprocess
import sys
import time
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Annotated, Any, Literal

import typer
from pydantic import BaseModel, Field
from rich.console import Console

app = typer.Typer(
    no_args_is_help=True,
    pretty_exceptions_enable=False,
    add_completion=False,
    help="Clone and install Igor's active repos",
)

console = Console()

GITS = Path.home() / "gits"
STATE = Path("~/.local/state/install_repos").expanduser()
CLAUDE_SKILLS = Path.home() / ".claude" / "skills"
WORK_MARKER = Path("/opt/facebook")  # only managed work Macs have it
GH_OWNER = "idvorkin"


Kind = Literal["os", "mac", "ios"]
KIND_TITLES: dict[str, str] = {
    "os": "Git Repos: OS",
    "mac": "Git Repos: OSX Apps",
    "ios": "Git Repos: iOS Apps",
}


class Repo(BaseModel):
    name: str
    kind: Kind = Field("os", description="os (tools), mac (Mac app) or ios (iOS app)")
    about: str = Field("", description="One line: what it is")
    owner: str = Field(GH_OWNER, description="GitHub account that holds the repo")
    install: list[str] = Field(
        default_factory=list, description="Shell commands run in the checkout"
    )
    marker: str = Field(
        "", description="Path (~ ok) that exists once installed; empty: the checkout"
    )
    note: str = Field("", description="Manual follow-up printed after install")
    home_only: bool = Field(False, description="Left off the work Mac")

    def installed(self, gits: Path) -> bool:
        if not self.marker:
            return (gits / self.name).exists()
        # exists() follows symlinks: a live-install link to a deleted build is missing
        return Path(self.marker).expanduser().exists()


# Claude Code skills every one of Igor's machines should have: name -> folder under ~/gits.
SKILLS: dict[str, str] = {
    name: f"chop-conventions/skills/{name}"
    for name in (
        "ammon architect-review background-usage bulk clock delegate-to-other-repo docs explainers gen-image "
        "gist-image image-explore image-read learn-from-session machine-doctor showboat up-to-date"
    ).split()
}
# ...and the ones only his home machines need.
HOME_SKILLS: dict[str, str] = {}


# Link the checkout as Alfred's preferences, backing up whatever was there.
ALFRED_LINK_PREFS = """
prefs="$HOME/Library/Application Support/Alfred/Alfred.alfredpreferences"
[ "$(readlink "$prefs")" = "$PWD" ] && exit 0
pkill -x Alfred; pkill -x "Alfred Preferences"
mkdir -p "$(dirname "$prefs")"
if [ -e "$prefs" ] || [ -L "$prefs" ]; then mv -n "$prefs" "$prefs.backup-$(date +%Y%m%d-%H%M%S)"; fi
ln -s "$PWD" "$prefs"
./tools/alfred_local_prefs.py apply
open -b com.runningwithcrayons.Alfred
"""

# Link Hand Control's gesture map to the one in settings, backing up whatever was there. The app reads it on arming.
HAND_CONTROL_LINK_MAP = """
map="$HOME/Library/Application Support/HandControl/control.txt"
src="$HOME/settings/config/hand-control/control.txt"
[ "$(readlink "$map")" = "$src" ] && exit 0
mkdir -p "$(dirname "$map")"
if [ -e "$map" ] || [ -L "$map" ]; then mv -n "$map" "$map.backup-$(date +%Y%m%d-%H%M%S)"; fi
ln -s "$src" "$map"
"""

# The settings checkout brings the job's plist, so the step runs this script from there.
MACHINE_DOCTOR_JOB = '"$HOME/settings/py/install_repos.py" machine-doctor'

# fmt: off
# iOS/watch apps are clone and update only: each app's own justfile builds and installs it on a device.
# What a locked Mac or phone stops: https://github.com/idvorkin/chop-conventions/blob/main/skills/ios-codev/locked-mac.md
REPOS: list[Repo] = [
    # OS: what the Mac runs on
    Repo(name="alfred", about="Alfred workflows (Igor Tools), including y", install=[ALFRED_LINK_PREFS],
         marker="~/Library/Application Support/Alfred/Alfred.alfredpreferences",
         note="Alfred: confirm Igor Tools under Workflows and activate the Powerpack"),
    # yabai is built from the fork by alfred's recipe, so alfred must come first
    Repo(name="yabai", about="tiling window manager (fork, with macOS 27 fixes)",
         install=["just -f ../alfred/justfile -d ../alfred yabai-install"],
         marker="~/.local/share/yabai-macos27", note="yabai: re-grant Accessibility if macOS prompts"),
    Repo(name="browser-tab-helper", about="Edge extension and native host: tabs from the command line",
         install=["node tools/host.js install"],
         marker="~/Library/Application Support/Microsoft Edge/NativeMessagingHosts/browser_tab_helper.json",
         note="browser-tab-helper: edge://extensions → Developer mode → Load unpacked → ~/gits/browser-tab-helper"),
    # The larry CLI that Alfred's Agent Send (`w`) shells out to
    Repo(name="cockpit", owner="idvorkin-ai-tools", about="larry CLI: send to an agent from Alfred",
         install=["mkdir -p ~/.local/bin && ln -sfn \"$PWD/larry.py\" ~/.local/bin/larry"],
         marker="~/.local/bin/larry",
         note="larry: put {\"url\": ..., \"token\": <COCKPIT_CONTROL_TOKEN>} in ~/.config/larry/config.json (chmod 600)"),
    # Home only for its login job; the skills above come from this checkout too
    Repo(name="chop-conventions", about="agent skills, and the recorder of what the Mac is busy with",
         install=[MACHINE_DOCTOR_JOB], home_only=True,
         marker="~/Library/LaunchAgents/com.idvorkin.machine-doctor.plist"),
    Repo(name="bug-kit", about="shared Swift package: in-app bug reports and what's new, for the native apps"),
    # OSX apps: install to /Applications (window-sweaters to ~/Applications)
    # Alfred's `sw` keyword drives the fork's raccoon, which the brew cask lacks
    Repo(name="window-sweaters", kind="mac", about="knitted window borders, plus Focused Window Only (fork)",
         install=["./scripts/build-app.sh", "python3 scripts/install-local.py"],
         marker="~/Applications/Window Sweaters.app"),
    Repo(name="igsnap", kind="mac", about="screenshot tool", install=["just install"],
         marker="/Applications/IgSnap.app"),
    Repo(name="magic-monitor-native", kind="mac", about="camera practice mirror with instant replay",
         install=["just install"], marker="/Applications/Magic Monitor.app"),
    # Its gesture map lives in settings, so every Mac gets the same buttons (y, Wispr and the pick need alfred first)
    Repo(name="hand-control", kind="mac", about="hands in the air drive the Mac: pinches, swipes, window picks",
         install=["just install", HAND_CONTROL_LINK_MAP], marker="/Applications/Hand Control.app",
         note="Hand Control: grant Camera on first run, and Accessibility when you first arm control (C)"),
    # Home only: it lets an agent read the screen. LC_SIGN_IDENTITY=- builds it on a Mac with no valid certificate.
    Repo(name="live-control", kind="mac", about="lets an agent on a call see the app, page and selection in front",
         install=["just install"], marker="/Applications/Live Control.app", home_only=True,
         note="Live Control: grant Accessibility on first run"),
    Repo(name="lcd-timer", kind="mac", about="countdown that looks like a gym's LED clock",
         install=["just install"], marker="/Applications/LCD Timer.app"),
    Repo(name="audio-debugger", kind="mac", about="see and hear how a mic sounds, with 20 s replay (also iPhone)",
         install=["just install"], marker="/Applications/Audio Debugger.app"),
    Repo(name="j20-cli", kind="mac", about="shows what each button and swipe on the J20 Bluetooth ring sends",
         install=["just install"], marker="/Applications/J20.app",
         note="J20: grant Input Monitoring and Bluetooth on first run"),
    # iOS apps
    # Its Mac Catalyst build (GrabberNative) installs to /Applications; the iPhone build stays clone only
    Repo(name="context-grabber", kind="ios", about="a humane mirror of the week: health, places, gym timer (also Mac)",
         install=["just setup", "just native-build-mac",
                  "ditto native/Build/Build/Products/Debug-maccatalyst/GrabberNative.app /Applications/GrabberNative.app"],
         marker="/Applications/GrabberNative.app"),
    Repo(name="exercise-analyzer", kind="ios", about="iPhone and Watch exercise analyzer"),
    Repo(name="think-a-card-trainer", kind="ios", about="iPhone and Watch card-memory trainer"),
    # Runs from its checkout: the login item points at build/Usage Analytics.app
    Repo(name="usage-analytics", kind="mac", about="private usage tracker, a menu-bar agent",
         install=["just app"], marker="~/gits/usage-analytics/build/Usage Analytics.app",
         note="Usage Analytics: add ~/gits/usage-analytics/build/Usage Analytics.app as a login item"),
    # Python CLIs installed as editable uv tools, so edits in the checkout take effect
    Repo(name="nlp", about="NLP explorations and CLIs (editable uv tool)", install=["uv tool install --force --editable ."]),
    Repo(name="kludge-cli", about="remap Royal Kludge keyboard keys (editable uv tool)", install=["uv tool install --force --editable ."]),
    Repo(name="s70-cli", about="control the SmallRig S70 mic: noise reduction, gain, EQ (editable uv tool)", install=["uv tool install --force --editable ."]),
    Repo(name="omnifocus_cli", about="OmniFocus from the command line (editable uv tool)", install=["uv tool install --force --editable ."]),
    Repo(name="tony_tesla", about="Tony the Tesla, deployed to modal (editable uv tool)", install=["uv tool install --force --editable ."]),
]
# fmt: on


class Runner(ABC):
    """Runs commands, so tests can swap in a fake."""

    @abstractmethod
    def run(self, cmd: list[str], cwd: Path | None = None) -> bool: ...

    @abstractmethod
    def output(self, cmd: list[str], cwd: Path | None = None) -> str | None:
        """The command's stdout, stripped, or None when it fails."""


class ShellRunner(Runner):
    def run(self, cmd: list[str], cwd: Path | None = None) -> bool:
        return subprocess.run(cmd, check=False, cwd=cwd).returncode == 0

    def output(self, cmd: list[str], cwd: Path | None = None) -> str | None:
        r = subprocess.run(cmd, check=False, cwd=cwd, capture_output=True, text=True)
        return r.stdout.strip() if r.returncode == 0 else None


runner: Runner = ShellRunner()


def is_work_mac() -> bool:
    return WORK_MARKER.exists()


def repos_for_machine() -> list[Repo]:
    return [r for r in REPOS if not (r.home_only and is_work_mac())]


def skills_for_machine() -> dict[str, str]:
    return SKILLS if is_work_mac() else SKILLS | HOME_SKILLS


def select_repos(names: list[str]) -> list[Repo]:
    """Return the named repos in REPOS order, or this machine's when none are named."""
    if not names:
        return repos_for_machine()
    known = {r.name for r in REPOS}
    unknown = [n for n in names if n not in known]
    if unknown:
        console.print(f"[red]Unknown repos: {', '.join(unknown)}[/red]")
        raise typer.Exit(1)
    return [r for r in REPOS if r.name in names]


def clone_repo(repo: Repo, gits: Path) -> bool:
    """Clone the repo unless a checkout already exists."""
    if (gits / repo.name).exists():
        console.print(f"  [dim]✓ {repo.name} already cloned[/dim]")
        return True
    gits.mkdir(parents=True, exist_ok=True)
    console.print(f"  [yellow]Cloning {repo.name}...[/yellow]")
    return runner.run(["gh", "repo", "clone", f"{repo.owner}/{repo.name}"], cwd=gits)


def update_repo(repo: Repo, gits: Path) -> bool | None:
    """Fast-forward the checkout. True: HEAD moved; False: no change; None: not updated."""
    cwd = gits / repo.name
    before = runner.output(["git", "rev-parse", "HEAD"], cwd)
    if not runner.run(["git", "pull", "--ff-only", "--no-autostash", "--quiet"], cwd):
        console.print(
            f"  [yellow]! {repo.name} not updated (dirty, diverged or offline)[/yellow]"
        )
        return None
    after = runner.output(["git", "rev-parse", "HEAD"], cwd)
    return before != after


def pending_file(repo: Repo) -> Path:
    """Exists from the start of an install until it succeeds, so the next run retries."""
    return STATE / f"{repo.name}.pending"


def install_repo(repo: Repo, gits: Path) -> bool:
    """Run the repo's install steps, stopping at the first failure."""
    pending = pending_file(repo)
    pending.parent.mkdir(parents=True, exist_ok=True)
    pending.touch()
    for step in repo.install:
        console.print(f"  [yellow]Installing {repo.name}...[/yellow]")
        if not runner.run(["bash", "-c", step], cwd=gits / repo.name):
            return False
    pending.unlink()
    return True


def report(failed: list[str], notes: list[str]) -> None:
    if notes:
        console.print("\n[bold cyan]Manual follow-ups:[/bold cyan]")
        for note in notes:
            console.print(f"  • {note}")
    if failed:
        console.print(f"\n[bold red]Failed: {', '.join(failed)}[/bold red]")
        raise typer.Exit(1)
    console.print("\n[bold green]All repos done.[/bold green]")


@app.command()
def clone(
    names: Annotated[
        list[str] | None, typer.Argument(help="Repos to clone (default: all)")
    ] = None,
):
    """Clone repos into ~/gits, skipping ones already there."""
    failed = [r.name for r in select_repos(names or []) if not clone_repo(r, GITS)]
    report(failed, [])


@app.command()
def install(
    names: Annotated[
        list[str] | None, typer.Argument(help="Repos to install (default: all)")
    ] = None,
    force: Annotated[
        bool, typer.Option("--force", "-f", help="Run install steps even if up to date")
    ] = False,
):
    """Clone or update repos, then run install steps where needed."""
    failed: list[str] = []
    notes: list[str] = []
    for repo in select_repos(names or []):
        fresh = not (GITS / repo.name).exists()
        if not clone_repo(repo, GITS):
            failed.append(repo.name)
            continue
        moved = True if fresh else update_repo(repo, GITS)
        unfinished = pending_file(repo).exists() or not repo.installed(GITS)
        if not (moved or force or unfinished):
            if moved is False:
                console.print(f"  [dim]✓ {repo.name} up to date[/dim]")
            continue
        if not install_repo(repo, GITS):
            failed.append(repo.name)
            continue
        if repo.note:
            notes.append(repo.note)
    report(failed, notes)


def split_alert(args: list[str]) -> tuple[str | None, list[str]]:
    """The --alert-cmd of a job's command, and the rest of the command."""
    parser = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
    parser.add_argument("--alert-cmd")
    found, rest = parser.parse_known_args(args)
    return found.alert_cmd or None, rest


def alert_script(command: str, env: dict[str, str]) -> str:
    # The shared job sets a PATH of its own, which may lack the folder of this Mac's alert tool.
    exports = [f"export {name}={shlex.quote(value)}" for name, value in env.items()]
    return "\n".join(["#!/bin/sh", *exports, command, ""])


def not_carried_over(
    job: dict[str, Any], rest: list[str], shared: dict[str, Any]
) -> list[str]:
    """Names, never values: every option of a different command, and each key the shared job sets otherwise or lacks."""
    options: list[str] = []
    command = shared["ProgramArguments"]
    if job["ProgramArguments"][-len(command) :] != command:
        # Also inside a `sh -c` line, whose options are not arguments of their own
        options = re.findall(r"(?<![\w-])--[a-z][\w-]*", " ".join(rest))
    ours = {"ProgramArguments", "AssociatedBundleIdentifiers"}
    keys = [key for key in job if key not in ours and job[key] != shared.get(key)]
    return [*dict.fromkeys(options), *keys]


@app.command("machine-doctor")
def machine_doctor(
    replace: Annotated[
        bool,
        typer.Option(
            "--replace",
            help="Replace a different job, keeping a copy and its alert command",
        ),
    ] = False,
):
    """Start the recorder of what this Mac is busy with at login, as Machine Doctor."""
    label, name = "com.idvorkin.machine-doctor", "Machine Doctor"
    source = Path(__file__).resolve().parent.parent / f"mac/launchagents/{label}.plist"
    shared = plistlib.loads(source.read_bytes())
    plist = Path.home() / f"Library/LaunchAgents/{label}.plist"
    program = (
        Path.home() / f"Applications/Background items/{name}.app/Contents/MacOS/{name}"
    )
    old = plist.read_bytes() if plist.exists() else None

    if old is not None:
        job = plistlib.loads(old)
        wanted = {
            **shared,
            "ProgramArguments": [str(program), *shared["ProgramArguments"]],
            "AssociatedBundleIdentifiers": label,
        }
        if job == wanted and program.exists():
            console.print(f"  [dim]✓ {name} already installed[/dim]")
            return
        if not replace:
            # It may carry this Mac's own settings, and replacing it brings a macOS notice.
            print(
                f"  ! {plist} differs from the shared job; left as it is. "
                "To replace it, run install_repos.py machine-doctor --replace"
            )
            return
        command, rest = split_alert(job["ProgramArguments"])
        alert = Path.home() / ".config/machine-doctor/alert"
        if command and alert.exists():
            if not os.access(alert, os.X_OK):
                print(f"  ! {alert} is not executable, so alerts would stop")
                raise typer.Exit(1)
            print(f"  ! {alert} was already there and stays; it now gets the alerts")
        elif command:
            alert.parent.mkdir(parents=True, exist_ok=True)
            alert.write_text(alert_script(command, job.get("EnvironmentVariables", {})))
            alert.chmod(0o700)
            print(f"  The alert command moved to {alert}")
        STATE.mkdir(parents=True, exist_ok=True)
        copy = STATE / f"{label}.{time.strftime('%Y%m%d-%H%M%S')}.plist"
        copy.write_bytes(old)
        print(f"  The old job is kept as {copy}")
        if lost := not_carried_over(job, rest, shared):
            print(f"  ! Not carried over from it: {', '.join(lost)}")
            if not command:
                print(f"  ! No alert command found in it; alerts need {alert}")

    (Path.home() / "Library/Logs").mkdir(parents=True, exist_ok=True)
    tool = GITS / "chop-conventions/skills/background-item/background_item.py"
    if runner.run([str(tool), "install", "--name", name, str(source)]):
        return
    if old is None:
        plist.unlink(missing_ok=True)  # so the next run tries again
        raise typer.Exit(1)
    # The tool can fail before or after it stopped the old job.
    if plist.read_bytes() != old:
        plist.write_bytes(old)
    domain = f"gui/{os.getuid()}"
    loaded = runner.output(["launchctl", "print", f"{domain}/{label}"]) is not None
    if loaded or runner.run(["launchctl", "bootstrap", domain, str(plist)]):
        print("  ! Not replaced; the old job is back")
    else:
        print(f"  ! Not replaced, and the old job did not start: {plist}")
    raise typer.Exit(1)


@app.command("list")
def list_repos(
    as_json: Annotated[bool, typer.Option("--json", help="Machine-readable")] = False,
):
    """List the repos by kind and whether each is installed."""
    if as_json:
        rows = [
            {"name": r.name, "kind": r.kind, "title": KIND_TITLES[r.kind],
             "about": r.about, "installed": r.installed(GITS)}
            for r in repos_for_machine()
        ]  # fmt: skip
        print(json.dumps(rows))
        return
    for kind, title in KIND_TITLES.items():
        console.print(f"[bold]{title}[/bold]")
        for repo in (r for r in repos_for_machine() if r.kind == kind):
            mark = "[green]✓[/green]" if repo.installed(GITS) else "[red]✗[/red]"
            console.print(f"  {mark} {repo.name} [dim]— {repo.about}[/dim]")


@app.command()
def doctor(
    fix: Annotated[
        bool, typer.Option("--fix", help="Link the missing skills (apps: use install)")
    ] = False,
):
    """Check this machine has Igor's skills, and show which apps it lacks. Exit 1 on a skill problem."""
    console.print(f"[bold]{'Work' if is_work_mac() else 'Home'} machine[/bold]")
    missing: list[str] = []
    for name, source in skills_for_machine().items():
        link, target = CLAUDE_SKILLS / name, GITS / source
        if link.exists():
            continue
        if fix and target.is_dir():
            CLAUDE_SKILLS.mkdir(parents=True, exist_ok=True)
            link.unlink(missing_ok=True)  # a dead link; exists() was False
            link.symlink_to(target)
            console.print(f"  [green]✓ linked {name}[/green]")
            continue
        missing.append(name)
        hint = "doctor --fix" if target.is_dir() else f"clone {source.split('/')[0]}"
        console.print(f"  [red]✗ skill {name}[/red] [dim]— {hint}[/dim]")
    wanted = skills_for_machine()
    links = sorted(CLAUDE_SKILLS.iterdir()) if CLAUDE_SKILLS.is_dir() else []
    dead = [p.name for p in links if p.name not in wanted and not p.exists()]
    for name in dead:
        console.print(f"  [red]✗ skill {name}[/red] [dim]— dead link, remove it[/dim]")
    if not (missing or dead):
        console.print(f"  [green]✓ all {len(wanted)} skills[/green]")
    absent = [r.name for r in repos_for_machine() if not r.installed(GITS)]
    if absent:
        console.print(f"  [dim]· not installed: {', '.join(absent)}[/dim]")
    if missing or dead:
        raise typer.Exit(1)


if __name__ == "__main__":
    sys.exit(app())
