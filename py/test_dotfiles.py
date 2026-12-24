#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.13"
# dependencies = ["pytest", "typer"]
# ///
"""Tests for the commands that vim, tmux and zsh config files run."""

import os
import re
import shlex
import subprocess
import sys
import uuid
from pathlib import Path

import pytest
import typer

sys.path.insert(0, str(Path(__file__).parent))
import vim_python

ROOT = Path(__file__).resolve().parent.parent


def test_vimrc_calls_vim_python_with_arguments_it_accepts() -> None:
    cli = typer.main.get_command(vim_python.app)
    calls = re.findall(r"`vim_python ([^`]+)`", (ROOT / "default_vimrc").read_text())
    assert calls
    for call in calls:
        name, *args = shlex.split(call.replace("<args>", ""))
        cli.commands[name].make_context(name, args)  # raises on a bad option


@pytest.fixture
def tmux_alias(tmp_path: Path):
    """Run a .tmux.conf alias on a private server; returns what the helper received."""
    log = tmp_path / "log"
    for name in ("rmux_helper", "tmux_helper"):
        fake = tmp_path / name
        fake.write_text(
            f'#!/bin/sh\nprintf "%s\\n" {name} "$TMUX_PANE" "$@" >"{log}"\n'
        )
        fake.chmod(0o755)
    conf = tmp_path / "tmux.conf"
    lines = (ROOT / "shared/.tmux.conf").read_text().splitlines()
    conf.write_text(
        "\n".join(line for line in lines if line.startswith("set -s command-alias"))
    )
    env = {k: v for k, v in os.environ.items() if not k.startswith("TMUX")}
    env |= {"PATH": f"{tmp_path}:{env['PATH']}", "SHELL": "/bin/sh"}
    tmux = ["tmux", "-L", f"test-{uuid.uuid4().hex[:8]}"]

    def run(*command: str) -> list[str]:
        subprocess.run([*tmux, *command], env=env, check=True, timeout=30)
        return log.read_text().splitlines()

    subprocess.run(
        [*tmux, "-f", str(conf), "new-session", "-d", "sleep 600"], env=env, check=True
    )
    yield run
    subprocess.run([*tmux, "kill-server"], env=env, check=False)


@pytest.mark.parametrize(
    ("alias", "expected"),
    [
        (["third"], ["rmux_helper", "%0", "third"]),
        (["third", "git diff | delta"], ["rmux_helper", "%0", "third", "git diff | delta"]),
        (["side-edit", "a b.py:42"], ["rmux_helper", "%0", "side-edit", "a b.py:42"]),
        (["side-run", "ls -l"], ["rmux_helper", "%0", "side-run", "ls -l"]),
        (["side-run", "--force", "ls"], ["rmux_helper", "%0", "side-run", "--force", "ls"]),
    ],
)  # fmt: skip
def test_tmux_alias_passes_its_arguments(tmux_alias, alias, expected) -> None:
    assert tmux_alias(*alias) == expected


def test_tmux_conf_only_calls_rmux_helper_commands_that_exist() -> None:
    main_rs = (ROOT / "rust/tmux_helper/src/main.rs").read_text()
    enum = main_rs.split("enum Commands {")[1].split("\n}")[0]
    known = {
        re.sub(r"(?<!^)(?=[A-Z])", "-", v).lower()
        for v in re.findall(r"^    ([A-Z]\w+)", enum, re.MULTILINE)
    }
    code = [
        line
        for line in (ROOT / "shared/.tmux.conf").read_text().splitlines()
        if not line.startswith("#")
    ]
    called = set(re.findall(r"rmux_helper ([a-z][a-z-]*)", "\n".join(code)))
    assert "pick-tui" in called
    assert called <= known


ZSH_INCLUDE = (ROOT / "shared/zsh_include.sh").read_text()


def zsh(script: str, cwd: Path) -> str:
    return subprocess.run(
        ["zsh", "-fc", script], cwd=cwd, check=True, text=True, stdout=subprocess.PIPE
    ).stdout


def test_airpods_audio_alias_names_the_device_in_full(tmp_path: Path) -> None:
    alias = next(
        line for line in ZSH_INCLUDE.splitlines() if "alias airpods_audio=" in line
    )
    out = zsh(
        f"{alias}\nSwitchAudioSource() {{ print -rl -- $argv; }}\neval $aliases[airpods_audio]",
        tmp_path,
    )
    device = "Igor's AirPods Pro"
    assert out.splitlines() == ["-s", device, "-t", "input", "-s", device]


@pytest.mark.parametrize(
    ("function", "git_command"), [("pgfrall", "fr"), ("pgpushall", "push")]
)
def test_git_all_runs_once_per_repo_and_lists_failures(
    tmp_path: Path, function: str, git_command: str
) -> None:
    for repo in ("bad", "good"):
        (tmp_path / repo / ".git").mkdir(parents=True)
    start = ZSH_INCLUDE.index("\n", ZSH_INCLUDE.index("alias gpushall="))
    end = ZSH_INCLUDE.index("\nalias weather=")
    out = zsh(
        f"""{ZSH_INCLUDE[start:end]}
        git() {{ echo "$2 $3" >> calls; [ "$2" = good ] || {{ echo no remote >&2; return 1; }}; }}
        {function}""",
        tmp_path,
    )
    calls = (tmp_path / "calls").read_text().splitlines()
    assert sorted(calls) == [f"bad {git_command}", f"good {git_command}"]
    summary = out.split("Errors occurred:")[1]
    assert "bad: no remote" in summary
    assert "good" not in summary


def test_bootstrap_makes_every_link(tmp_path: Path) -> None:
    home, stubs = tmp_path / "home", tmp_path / "bin"
    home.mkdir()
    stubs.mkdir()
    for name in ("git", "gh", "brew"):
        (stubs / name).write_text("#!/bin/sh\nexit 1\n")
        (stubs / name).chmod(0o755)
    env = {"HOME": str(home), "PATH": f"{stubs}:/usr/bin:/bin"}
    bootstrap = (ROOT / "bootstrap.sh").read_text()
    # ~/settings does not exist in the scratch home, so the installers cannot run.
    subprocess.run(
        ["bash", "-c", bootstrap], env=env, cwd=home, capture_output=True, check=False
    )
    links = re.findall(r"^ln -sfn (~/settings/\S+)\s+~/(\S+)", bootstrap, re.MULTILINE)
    assert links
    assert [name for _, name in links if not (home / name).is_symlink()] == []
    assert [
        src for src, _ in links if not (ROOT / src.removeprefix("~/settings/")).exists()
    ] == []


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-v"]))
