#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["typer", "rich", "pydantic", "pytest"]
# ///
"""Tests for install_repos.py"""

import json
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
LABEL = "com.idvorkin.machine-doctor"
SHARED = ROOT / f"mac/launchagents/{LABEL}.plist"
CONVENTIONS = Path.home() / "gits/chop-conventions/skills"
BACKGROUND_ITEM = CONVENTIONS / "background-item"

needs_tool = pytest.mark.skipif(
    sys.platform != "darwin" or not (BACKGROUND_ITEM / "scratch_mac.py").exists(),
    reason="needs a Mac with chop-conventions in ~/gits, whose background-item installs the job",
)


def script(path: Path, body: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"#!/bin/sh\n{body}\n")
    path.chmod(0o755)


@pytest.fixture
def mac(tmp_path):
    """The background-item tool's own scratch Mac, with this checkout as ~/settings.

    Its launchctl is swapped for one that, like launchd, refuses a label that is
    still loaded, and any program named in ~/refused.
    """
    sys.path.insert(0, str(BACKGROUND_ITEM))
    from scratch_mac import ScratchMac

    mac = ScratchMac(tmp_path)
    (mac.home / "settings").symlink_to(ROOT)
    skills = mac.home / "gits/chop-conventions/skills"
    skills.mkdir(parents=True)
    (skills / "background-item").symlink_to(BACKGROUND_ITEM)
    script(skills / "machine-doctor/tools/machine_doctor.py", 'printf "%s\\n" "$@"')
    script(
        tmp_path / "commands/launchctl",
        """
echo "launchctl $*" >> "$HOME/calls"
mkdir -p "$HOME/loaded"
case $1 in
    print) [ -e "$HOME/loaded/$(basename "$2")" ] ;;
    bootout) rm "$HOME/loaded/$(basename "$2")" || exit 3 ;;
    bootstrap)
        [ ! -e "$HOME/loaded/$(basename "$3" .plist)" ] || exit 5
        [ ! -e "$HOME/refused" ] || ! grep -qf "$HOME/refused" "$3" || exit 5
        cp "$3" "$HOME/loaded/$(basename "$3" .plist)" ;;
esac
""",
    )
    return mac


def install_recorder(mac) -> subprocess.CompletedProcess[str]:
    """What `install_repos.py install chop-conventions` runs in the checkout."""
    [repo] = [r for r in install_repos.REPOS if r.name == "chop-conventions"]
    [step] = repo.install
    return mac.run("bash", "-c", step)


def replace_recorder(mac) -> subprocess.CompletedProcess[str]:
    installer = ROOT / "py/install_repos.py"
    return mac.run(sys.executable, installer, "machine-doctor", "--replace")


def job_file(mac) -> Path:
    return mac.agents / f"{LABEL}.plist"


def running(mac) -> bytes:
    """The plist launchd holds, which can differ from the file."""
    return (mac.home / "loaded" / LABEL).read_bytes()


def has_own_job(mac, command: list[str], **keys: object) -> bytes:
    """A Mac like Igor's MacBook Air: its job starts the script itself, with alerts."""
    job = {"Label": LABEL, "ProgramArguments": command, "RunAtLoad": True, **keys}
    raw = plistlib.dumps(job)
    for path in (job_file(mac), mac.home / "loaded" / LABEL):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
    return raw


def with_alerts(command: str) -> list[str]:
    return ["/x/machine_doctor.py", "watch", "--alert-cmd", command]


# Igor's plan for the recorder: one login job file for both Macs, and the one already
# running on the MacBook Air, which has alerts, changes only when asked. On December 31,
# 2026 Igor added that macOS must say what the item is: Machine Doctor, not sh or uv.


@needs_tool
def test_recorder_job_is_installed_and_started_once(mac):
    assert install_recorder(mac).returncode == 0
    before = mac.calls("launchctl bootstrap")
    again = install_recorder(mac)
    assert again.returncode == 0 and "Machine Doctor already installed" in again.stdout
    assert mac.calls("launchctl bootstrap") == before and len(before) == 1

    job = plistlib.loads(running(mac))
    app = mac.home / "Applications/Background items/Machine Doctor.app"
    assert job["ProgramArguments"][0] == f"{app}/Contents/MacOS/Machine Doctor"
    assert job["AssociatedBundleIdentifiers"] == mac.bundle_id("Machine Doctor")
    shared = plistlib.loads(SHARED.read_bytes())
    assert job["ProgramArguments"][1:] == shared["ProgramArguments"]


@needs_tool
def test_recorder_job_already_on_the_mac_stays_until_replaced(mac):
    old = has_own_job(
        mac,
        with_alerts("my-alert --to 'the Air'"),
        EnvironmentVariables={"PATH": f"{mac.home}/own tools:/usr/bin:/bin"},
    )
    result = install_recorder(mac)
    assert result.returncode == 0
    assert "install_repos.py machine-doctor --replace" in result.stdout
    assert job_file(mac).read_bytes() == running(mac) == old
    assert mac.calls("launchctl") == []

    result = replace_recorder(mac)
    assert result.returncode == 0, result.stdout + result.stderr
    first = plistlib.loads(running(mac))["ProgramArguments"][0]
    assert Path(first).name == "Machine Doctor"
    [kept] = (mac.home / ".local/state/install_repos").glob("*.plist")
    assert kept.read_bytes() == old

    # The alert still finds its own tool, under the PATH the shared job sets
    script(mac.home / "own tools/my-alert", 'echo "$@"; cat')
    alert = mac.home / ".config/machine-doctor/alert"
    env = {"HOME": str(mac.home), "PATH": "/usr/bin:/bin"}
    said = subprocess.run(
        [alert], input="hot", env=env, capture_output=True, text=True, check=True
    )
    assert said.stdout == "--to the Air\nhot"


@needs_tool
def test_replacing_the_earlier_shared_job_moves_no_alert(mac):
    """ig-mbp-home's case: the shared plist as it was installed before, sh first."""
    old = SHARED.read_bytes()
    for path in (job_file(mac), mac.home / "loaded" / LABEL):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(old)
    result = replace_recorder(mac)
    assert result.returncode == 0, result.stdout + result.stderr
    first = plistlib.loads(running(mac))["ProgramArguments"][0]
    assert Path(first).name == "Machine Doctor"
    [kept] = (mac.home / ".local/state/install_repos").glob("*.plist")
    assert kept.read_bytes() == old
    assert not (mac.home / ".config/machine-doctor/alert").exists()
    assert "Not carried over" not in result.stdout


@needs_tool
@pytest.mark.parametrize(
    ("command", "lost", "alerts_found"),
    [
        (
            [*with_alerts("my-alert --to me"), "--hold", "9m"],
            "--hold, StandardOutPath",
            True,
        ),
        (
            ["/bin/sh", "-c", "/x/machine_doctor.py watch --alert-cmd my-alert"],
            "--alert-cmd, StandardOutPath",
            False,
        ),
    ],
)
def test_replacing_names_what_it_does_not_carry_over(mac, command, lost, alerts_found):
    has_own_job(mac, command, KeepAlive=True, StandardOutPath="/tmp/secret.log")
    result = replace_recorder(mac)
    assert result.returncode == 0
    assert f"Not carried over from it: {lost}\n" in result.stdout
    assert ("No alert command found" not in result.stdout) == alerts_found
    assert "secret" not in result.stdout and "9m" not in result.stdout


@needs_tool
def test_replacing_keeps_an_alert_script_already_there(mac):
    alert = mac.home / ".config/machine-doctor/alert"
    script(alert, "echo mine")
    mine = alert.read_text()
    old = has_own_job(mac, with_alerts("other"))
    alert.chmod(0o644)  # the shared job would skip it, and alerts would stop
    assert replace_recorder(mac).returncode == 1
    assert running(mac) == old
    alert.chmod(0o755)
    assert replace_recorder(mac).returncode == 0
    assert alert.read_text() == mine


@needs_tool
@pytest.mark.parametrize("why", ["does not load", "no signature"])
def test_failed_replace_leaves_the_old_job_running(mac, why):
    old = has_own_job(mac, with_alerts("my-alert"))
    if why == "does not load":
        (mac.home / "refused").write_text("Machine Doctor.app\n")
    else:
        (mac.home / "identities").write_text("     0 valid identities found\n")
    result = replace_recorder(mac)
    assert result.returncode == 1
    assert "the old job is back" in result.stdout
    assert job_file(mac).read_bytes() == running(mac) == old


@needs_tool
def test_recorder_job_that_does_not_start_is_retried(mac):
    (mac.home / "refused").write_text("Machine Doctor.app\n")
    assert install_recorder(mac).returncode == 1
    assert not job_file(mac).exists()
    (mac.home / "refused").unlink()
    assert install_recorder(mac).returncode == 0
    assert job_file(mac).read_bytes() == running(mac)


@needs_tool
def test_recorder_samples_once_a_minute_and_alerts_only_where_asked(mac):
    assert install_recorder(mac).returncode == 0
    job = plistlib.loads(job_file(mac).read_bytes())
    assert job["RunAtLoad"] is True
    log = mac.home / "Library/Logs/machine-doctor.log"

    def started_with() -> list[str]:
        log.unlink(missing_ok=True)
        env = {"HOME": str(mac.home), **job["EnvironmentVariables"]}
        subprocess.run(job["ProgramArguments"], env=env, check=True)
        return log.read_text().splitlines()

    assert started_with() == ["watch", "--interval", "60"]
    alert = mac.home / ".config/machine-doctor/alert"
    script(alert, "cat")
    assert started_with()[3:] == ["--alert-cmd", f"'{alert}'"]


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-v"]))
