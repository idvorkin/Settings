#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["typer", "rich", "pydantic", "pytest"]
# ///
"""Tests for install_repos.py"""

import json
import os
import plistlib
import subprocess
import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner

sys.path.insert(0, str(Path(__file__).parent))
import install_repos
from install_repos import Repo, Runner


class MockRunner(Runner):
    """Records run() calls; output() hands out `heads` in turn (rev-parse HEAD)."""

    def __init__(self, fail_on: str | None = None, heads: list[str] | None = None):
        self.calls: list[tuple[list[str], Path | None]] = []
        self.fail_on = fail_on
        self.heads = list(heads or [])

    def run(self, cmd: list[str], cwd: Path | None = None) -> bool:
        self.calls.append((cmd, cwd))
        return not (self.fail_on and any(self.fail_on in part for part in cmd))

    def output(self, cmd: list[str], cwd: Path | None = None) -> str | None:
        return self.heads.pop(0) if self.heads else "same"


PULL = ["git", "pull", "--ff-only", "--no-autostash", "--quiet"]


@pytest.fixture
def env(tmp_path, monkeypatch):
    mock = MockRunner()
    monkeypatch.setattr(install_repos, "runner", mock)
    monkeypatch.setattr(install_repos, "GITS", tmp_path)
    monkeypatch.setattr(install_repos, "STATE", tmp_path / "state")
    monkeypatch.setattr(install_repos, "WORK_MARKER", tmp_path / "work-marker")
    monkeypatch.setattr(
        install_repos,
        "REPOS",
        [
            Repo(name="tool", install=["make install"], note="grant access"),
            Repo(name="app"),
        ],
    )
    return mock, tmp_path


cli = CliRunner()


def test_clone_skips_existing_checkout(env):
    mock, gits = env
    (gits / "tool").mkdir()
    result = cli.invoke(install_repos.app, ["clone"])
    assert result.exit_code == 0
    assert mock.calls == [(["gh", "repo", "clone", "idvorkin/app"], gits)]


def test_install_runs_steps_in_checkout_and_prints_notes(env):
    mock, gits = env
    result = cli.invoke(install_repos.app, ["install", "tool"])
    assert result.exit_code == 0
    assert mock.calls == [
        (["gh", "repo", "clone", "idvorkin/tool"], gits),
        (["bash", "-c", "make install"], gits / "tool"),
    ]
    assert "grant access" in result.output


def test_install_reports_failure_and_continues(env, monkeypatch):
    mock = MockRunner(fail_on="make install")
    monkeypatch.setattr(install_repos, "runner", mock)
    result = cli.invoke(install_repos.app, ["install"])
    assert result.exit_code == 1
    assert "Failed: tool" in result.output
    assert any(cmd[-1] == "idvorkin/app" for cmd, _ in mock.calls)


def test_failed_install_is_retried_on_the_next_run(env, monkeypatch):
    _, gits = env
    (gits / "tool").mkdir()
    make = ["bash", "-c", "make install"]

    def run_install(mock):
        monkeypatch.setattr(install_repos, "runner", mock)
        result = cli.invoke(install_repos.app, ["install", "tool"])
        return result.exit_code, [cmd for cmd, _ in mock.calls].count(make)

    assert run_install(MockRunner(fail_on="make", heads=["a", "b"])) == (1, 1)
    assert run_install(MockRunner()) == (0, 1)
    assert run_install(MockRunner()) == (0, 0)


def test_clone_uses_repo_owner(env, monkeypatch):
    mock, gits = env
    monkeypatch.setattr(
        install_repos, "REPOS", [Repo(name="tool", owner="someone-else")]
    )
    result = cli.invoke(install_repos.app, ["clone"])
    assert result.exit_code == 0
    assert mock.calls == [(["gh", "repo", "clone", "someone-else/tool"], gits)]


def test_unknown_repo_exits(env):
    mock, _ = env
    result = cli.invoke(install_repos.app, ["install", "nope"])
    assert result.exit_code == 1
    assert "Unknown repos: nope" in result.output
    assert mock.calls == []


def test_existing_up_to_date_repo_is_pulled_not_reinstalled(env):
    mock, gits = env
    (gits / "tool").mkdir()
    result = cli.invoke(install_repos.app, ["install", "tool"])
    assert result.exit_code == 0
    assert mock.calls == [(PULL, gits / "tool")]
    assert "up to date" in result.output


def test_pull_that_moves_head_reinstalls(env, monkeypatch):
    mock = MockRunner(heads=["old", "new"])
    monkeypatch.setattr(install_repos, "runner", mock)
    gits = env[1]
    (gits / "tool").mkdir()
    result = cli.invoke(install_repos.app, ["install", "tool"])
    assert result.exit_code == 0
    assert mock.calls == [
        (PULL, gits / "tool"),
        (["bash", "-c", "make install"], gits / "tool"),
    ]


def test_missing_marker_reinstalls_without_new_commits(env, monkeypatch):
    mock, gits = env
    (gits / "tool").mkdir()
    monkeypatch.setattr(
        install_repos, "REPOS",
        [Repo(name="tool", install=["make install"], marker=str(gits / "nope"))],
    )  # fmt: skip
    result = cli.invoke(install_repos.app, ["install", "tool"])
    assert result.exit_code == 0
    assert (["bash", "-c", "make install"], gits / "tool") in mock.calls


def test_failed_pull_is_reported_and_run_continues(env, monkeypatch):
    mock = MockRunner(fail_on="--ff-only")
    monkeypatch.setattr(install_repos, "runner", mock)
    gits = env[1]
    (gits / "tool").mkdir()
    (gits / "app").mkdir()
    result = cli.invoke(install_repos.app, ["install"])
    assert result.exit_code == 0
    assert "tool not updated" in result.output
    assert "app not updated" in result.output
    assert "up to date" not in result.output


def test_list_json_reports_kind_and_installed(env):
    _, gits = env
    (gits / "app").mkdir()
    result = cli.invoke(install_repos.app, ["list", "--json"])
    rows = {r["name"]: r for r in json.loads(result.output)}
    assert rows["app"]["installed"] is True
    assert rows["tool"]["installed"] is False
    assert rows["tool"]["title"] == "Git Repos: OS"


def test_home_only_repo_is_left_off_the_work_mac(env, monkeypatch):
    _, tmp = env
    monkeypatch.setattr(
        install_repos, "REPOS", [Repo(name="a"), Repo(name="b", home_only=True)]
    )
    assert [r.name for r in install_repos.select_repos([])] == ["a", "b"]
    (tmp / "work-marker").mkdir()
    assert [r.name for r in install_repos.select_repos([])] == ["a"]
    assert [r.name for r in install_repos.select_repos(["b"])] == ["b"]


@pytest.fixture
def skills(env, monkeypatch):
    """One shared skill and one home skill, both cloned, neither linked."""
    _, gits = env
    links = gits / "links"
    monkeypatch.setattr(install_repos, "CLAUDE_SKILLS", links)
    monkeypatch.setattr(install_repos, "SKILLS", {"clock": "conv/clock"})
    monkeypatch.setattr(install_repos, "HOME_SKILLS", {"driver": "driver/skill"})
    (gits / "conv/clock").mkdir(parents=True)
    (gits / "driver/skill").mkdir(parents=True)
    return gits, links


def test_doctor_reports_then_fixes_missing_skills(skills):
    gits, links = skills
    result = cli.invoke(install_repos.app, ["doctor"])
    assert result.exit_code == 1
    assert "clock" in result.output and "driver" in result.output
    assert not links.exists()
    assert cli.invoke(install_repos.app, ["doctor", "--fix"]).exit_code == 0
    assert (links / "driver").resolve() == (gits / "driver/skill").resolve()
    assert cli.invoke(install_repos.app, ["doctor"]).exit_code == 0


def test_doctor_on_the_work_mac_skips_home_skills(skills):
    gits, _ = skills
    (gits / "work-marker").mkdir()
    result = cli.invoke(install_repos.app, ["doctor"])
    assert "Work machine" in result.output
    assert "driver" not in result.output


def test_doctor_reports_a_dead_link_but_leaves_it(skills):
    _, links = skills
    links.mkdir()
    (links / "old").symlink_to(links / "gone")
    result = cli.invoke(install_repos.app, ["doctor", "--fix"])
    assert result.exit_code == 1
    assert "old" in result.output
    assert (links / "old").is_symlink()


ROOT = Path(__file__).resolve().parent.parent
JOB = "com.idvorkin.machine-doctor.plist"


def script(path: Path, body: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"#!/bin/sh\n{body}\n")
    path.chmod(0o755)


@pytest.fixture
def home(tmp_path):
    """A scratch home with this checkout as ~/settings and a stand-in launchctl.

    Like launchd, it refuses to load a label that is still loaded.
    """
    (tmp_path / "settings").symlink_to(ROOT)
    script(
        tmp_path / "bin/launchctl",
        """
case $1 in
    print) [ -e "$HOME/loaded" ]; exit ;;
    bootout) rm "$HOME/loaded" || exit 3 ;;
    bootstrap) [ ! -e "$HOME/loaded" ] || exit 5; cp "$3" "$HOME/loaded" ;;
esac
echo "$@" >> "$HOME/launchctl.log"
""",
    )
    return tmp_path


def install_recorder(home: Path) -> subprocess.CompletedProcess[str]:
    env = {"HOME": str(home), "PATH": f"{home}/bin:{os.environ['PATH']}"}
    step = ["bash", "-c", install_repos.MACHINE_DOCTOR_JOB]
    return subprocess.run(step, env=env, capture_output=True, text=True, check=False)


# Igor's plan for the recorder: one login job file for both Macs, and the one
# already running on his MacBook Air, which has alerts, is not touched.


def test_recorder_job_is_installed_and_started_once(home):
    job = home / "Library/LaunchAgents" / JOB
    assert install_recorder(home).returncode == 0
    assert install_recorder(home).returncode == 0
    assert job.read_bytes() == (ROOT / "mac/launchagents" / JOB).read_bytes()
    assert (home / "launchctl.log").read_text().splitlines() == [
        f"bootstrap gui/{os.getuid()} {job}"
    ]


def test_recorder_job_already_on_the_mac_stays_until_deleted(home):
    job = home / "Library/LaunchAgents" / JOB
    job.parent.mkdir(parents=True)
    job.write_text("the Air's own job")
    (home / "loaded").write_text("the Air's own job")
    result = install_recorder(home)
    assert result.returncode == 0
    assert "left as it is" in result.stdout
    assert job.read_text() == "the Air's own job"
    assert not (home / "launchctl.log").exists()

    # The switch the message names, with the old job still loaded
    assert "delete it and run install_repos.py install" in result.stdout
    job.unlink()
    assert install_recorder(home).returncode == 0
    shared = (ROOT / "mac/launchagents" / JOB).read_bytes()
    assert (home / "loaded").read_bytes() == shared == job.read_bytes()


def test_recorder_job_that_does_not_start_is_retried(home):
    script(home / "bin/launchctl", "exit 5")  # its answer when a job cannot load
    assert install_recorder(home).returncode == 1
    assert not (home / "Library/LaunchAgents" / JOB).exists()


def test_recorder_samples_once_a_minute_and_alerts_only_where_asked(home):
    script(
        home / "gits/chop-conventions/skills/machine-doctor/tools/machine_doctor.py",
        'printf "%s\\n" "$@"',
    )
    log = home / "Library/Logs/machine-doctor.log"
    log.parent.mkdir(parents=True)
    job = plistlib.loads((ROOT / "mac/launchagents" / JOB).read_bytes())
    assert job["RunAtLoad"] is True

    def started_with() -> list[str]:
        log.unlink(missing_ok=True)
        env = {"HOME": str(home), **job["EnvironmentVariables"]}
        subprocess.run(job["ProgramArguments"], env=env, check=True)
        return log.read_text().splitlines()

    assert started_with() == ["watch", "--interval", "60"]
    alert = home / ".config/machine-doctor/alert"
    script(alert, "cat")
    assert started_with()[3:] == ["--alert-cmd", f"'{alert}'"]


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-v"]))
