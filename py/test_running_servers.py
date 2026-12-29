#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["pytest", "typer", "rich"]
# ///
"""Tests for running_servers.

Uses a MockAdapter, or recorded lsof and ps output, so tests work on any platform
without touching real /proc or lsof.

Run directly with uv (no venv setup needed):
    ./test_running_servers.py
"""

import subprocess
import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner

# Make sibling running_servers.py importable regardless of cwd.
sys.path.insert(0, str(Path(__file__).parent))

import running_servers  # noqa: E402
from running_servers import (  # noqa: E402
    MacOSAdapter,
    PlatformAdapter,
    ServerFinder,
    app,
)


class MockAdapter(PlatformAdapter):
    """Configurable adapter for tests.

    servers: list of dicts with keys: port, pid, cwd, name, cmdline, ppid
    """

    def __init__(self, servers: list[dict]):
        self._by_pid = {s["pid"]: s for s in servers}
        self._ports = {s["port"]: s["pid"] for s in servers}

    def get_listening_ports(self) -> dict[int, int]:
        return dict(self._ports)

    def get_process_cwd(self, pid: int) -> Path | None:
        s = self._by_pid.get(pid)
        return Path(s["cwd"]) if s and s.get("cwd") else None

    def get_process_name(self, pid: int) -> str | None:
        s = self._by_pid.get(pid)
        return s["name"] if s else None

    def get_process_cmdline(self, pid: int) -> str | None:
        s = self._by_pid.get(pid)
        return s["cmdline"] if s else None

    def get_parent_pid(self, pid: int) -> int | None:
        s = self._by_pid.get(pid)
        return s.get("ppid") if s else None


# --- ServerFinder unit tests (using MockAdapter directly) ---


def test_find_for_directory_matches(tmp_path):
    adapter = MockAdapter(
        [
            {
                "port": 4000,
                "pid": 100,
                "cwd": str(tmp_path),
                "name": "ruby",
                "cmdline": "jekyll serve",
            },
        ]
    )
    finder = ServerFinder(adapter)
    servers = finder.find_for_directory(tmp_path)
    assert len(servers) == 1
    assert servers[0]["port"] == 4000
    assert servers[0]["cmdline"] == "jekyll serve"


def test_find_for_directory_excludes_other_dirs(tmp_path):
    other = tmp_path / "other"
    other.mkdir()
    target = tmp_path / "target"
    target.mkdir()
    adapter = MockAdapter(
        [
            {
                "port": 4000,
                "pid": 100,
                "cwd": str(other),
                "name": "ruby",
                "cmdline": "jekyll serve",
            },
        ]
    )
    finder = ServerFinder(adapter)
    assert finder.find_for_directory(target) == []


# --- CLI tests: reproduce issue #60 and lock in the fix ---


@pytest.fixture
def runner():
    return CliRunner()


def _patch_adapter(monkeypatch, servers: list[dict]):
    """Replace get_adapter so CLI commands use our MockAdapter."""
    monkeypatch.setattr(running_servers, "get_adapter", lambda: MockAdapter(servers))


def test_check_no_servers_exits_nonzero(runner, monkeypatch, tmp_path):
    """check on an empty dir must exit non-zero so shell callers can react."""
    _patch_adapter(monkeypatch, [])
    result = runner.invoke(app, ["check", str(tmp_path)])
    assert result.exit_code != 0, result.output
    assert "No servers" in result.output


def test_check_with_server_exits_zero(runner, monkeypatch, tmp_path):
    _patch_adapter(
        monkeypatch,
        [
            {
                "port": 4000,
                "pid": 100,
                "cwd": str(tmp_path),
                "name": "ruby",
                "cmdline": "jekyll serve",
            }
        ],
    )
    result = runner.invoke(app, ["check", str(tmp_path)])
    assert result.exit_code == 0, result.output
    assert "4000" in result.output


def test_check_port_filter_mismatch_exits_nonzero(runner, monkeypatch, tmp_path):
    """Issue #60 core case: stray node on :40816 should not satisfy
    `check --port 4000`."""
    _patch_adapter(
        monkeypatch,
        [
            {
                "port": 40816,
                "pid": 200,
                "cwd": str(tmp_path),
                "name": "node",
                "cmdline": "node some-dev-tool.js",
            }
        ],
    )
    result = runner.invoke(app, ["check", str(tmp_path), "--port", "4000"])
    assert result.exit_code != 0, result.output
    assert "4000" in result.output  # mentions the expected port


def test_check_port_filter_match_exits_zero(runner, monkeypatch, tmp_path):
    _patch_adapter(
        monkeypatch,
        [
            {
                "port": 4000,
                "pid": 100,
                "cwd": str(tmp_path),
                "name": "ruby",
                "cmdline": "jekyll serve",
            },
            {
                "port": 40816,
                "pid": 200,
                "cwd": str(tmp_path),
                "name": "node",
                "cmdline": "node some-dev-tool.js",
            },
        ],
    )
    result = runner.invoke(app, ["check", str(tmp_path), "--port", "4000"])
    assert result.exit_code == 0, result.output


def test_check_process_filter_mismatch_exits_nonzero(runner, monkeypatch, tmp_path):
    _patch_adapter(
        monkeypatch,
        [
            {
                "port": 40816,
                "pid": 200,
                "cwd": str(tmp_path),
                "name": "node",
                "cmdline": "node some-dev-tool.js",
            }
        ],
    )
    result = runner.invoke(app, ["check", str(tmp_path), "--process", "jekyll"])
    assert result.exit_code != 0, result.output


def test_check_process_filter_match_exits_zero(runner, monkeypatch, tmp_path):
    _patch_adapter(
        monkeypatch,
        [
            {
                "port": 4000,
                "pid": 100,
                "cwd": str(tmp_path),
                "name": "ruby",
                "cmdline": "jekyll serve",
            }
        ],
    )
    result = runner.invoke(app, ["check", str(tmp_path), "--process", "jekyll"])
    assert result.exit_code == 0, result.output


# --- plan_run unit tests (pure decision logic, no exec) ---


def _jekyll(port, pid, cwd, livereload_port=None):
    """Helper: a jekyll server record (optionally its livereload sibling)."""
    rows = [
        {
            "port": port,
            "pid": pid,
            "cwd": str(cwd),
            "name": "ruby",
            "cmdline": f"jekyll serve --port {port}",
        }
    ]
    if livereload_port is not None:
        rows.append(
            {
                "port": livereload_port,
                "pid": pid,  # same process, second socket
                "cwd": str(cwd),
                "name": "ruby",
                "cmdline": f"jekyll serve --port {port}",
            }
        )
    return rows


def test_plan_run_clear_dir_picks_requested(tmp_path):
    finder = ServerFinder(MockAdapter([]))
    plan = finder.plan_run(tmp_path, process="jekyll", http=4000, livereload=35729)
    assert plan["conflict"] == []
    assert plan["http"] == 4000
    assert plan["livereload"] == 35729


def test_plan_run_conflict_when_jekyll_here(tmp_path):
    finder = ServerFinder(MockAdapter(_jekyll(4000, 100, tmp_path)))
    plan = finder.plan_run(tmp_path, process="jekyll", http=4000)
    assert len(plan["conflict"]) == 1
    assert plan["conflict"][0]["port"] == 4000


def test_plan_run_dedupes_multi_port_server(tmp_path):
    """A jekyll holding http+livereload is ONE conflict, not two."""
    finder = ServerFinder(
        MockAdapter(_jekyll(4000, 100, tmp_path, livereload_port=35729))
    )
    plan = finder.plan_run(tmp_path, process="jekyll", http=4000)
    assert len(plan["conflict"]) == 1


def test_plan_run_other_dir_does_not_conflict_and_drifts(tmp_path):
    """blog4 on :4000 in another dir → no conflict, this repo drifts to :4001."""
    other = tmp_path / "blog4"
    other.mkdir()
    here = tmp_path / "blog6"
    here.mkdir()
    finder = ServerFinder(MockAdapter(_jekyll(4000, 100, other, livereload_port=35729)))
    plan = finder.plan_run(here, process="jekyll", http=4000, livereload=35729)
    assert plan["conflict"] == []
    assert plan["http"] == 4001
    assert plan["http_owner"] == str(other)
    assert plan["livereload"] == 35730


def test_plan_run_non_matching_process_is_not_a_conflict(tmp_path):
    """A serena/node server in this dir must not block a jekyll launch."""
    finder = ServerFinder(
        MockAdapter(
            [
                {
                    "port": 24283,
                    "pid": 200,
                    "cwd": str(tmp_path),
                    "name": "python",
                    "cmdline": "serena start-mcp-server",
                }
            ]
        )
    )
    plan = finder.plan_run(tmp_path, process="jekyll", http=4000)
    assert plan["conflict"] == []
    assert plan["http"] == 4000


# --- run CLI tests ---


def test_run_dry_run_substitutes_ports(runner, monkeypatch, tmp_path):
    _patch_adapter(monkeypatch, [])
    result = runner.invoke(
        app,
        [
            "run",
            "--dir",
            str(tmp_path),
            "--process",
            "jekyll",
            "--http",
            "4000",
            "--livereload",
            "35729",
            "--dry-run",
            "--",
            "jekyll",
            "serve",
            "--port",
            "{http}",
            "--livereload-port",
            "{livereload}",
        ],
    )
    assert result.exit_code == 0, result.output
    assert "jekyll serve --port 4000 --livereload-port 35729" in result.stdout


def test_run_fails_when_already_here(runner, monkeypatch, tmp_path):
    _patch_adapter(monkeypatch, _jekyll(4000, 100, tmp_path))
    result = runner.invoke(
        app,
        [
            "run",
            "--dir",
            str(tmp_path),
            "--process",
            "jekyll",
            "--dry-run",
            "--",
            "jekyll",
            "serve",
        ],
    )
    assert result.exit_code == 1, result.output
    assert "already running here" in result.output


def test_run_drifts_off_busy_port(runner, monkeypatch, tmp_path):
    other = tmp_path / "blog4"
    other.mkdir()
    here = tmp_path / "blog6"
    here.mkdir()
    _patch_adapter(monkeypatch, _jekyll(4000, 100, other))
    result = runner.invoke(
        app,
        [
            "run",
            "--dir",
            str(here),
            "--process",
            "jekyll",
            "--http",
            "4000",
            "--dry-run",
            "--",
            "jekyll",
            "serve",
            "--port",
            "{http}",
        ],
    )
    assert result.exit_code == 0, result.output
    assert "jekyll serve --port 4001" in result.stdout


def test_run_rejects_unfilled_livereload_placeholder(runner, monkeypatch, tmp_path):
    _patch_adapter(monkeypatch, [])
    result = runner.invoke(
        app,
        [
            "run",
            "--dir",
            str(tmp_path),
            "--dry-run",
            "--",
            "jekyll",
            "--livereload-port",
            "{livereload}",
        ],
    )
    assert result.exit_code == 2, result.output


# --- version command (used by callers to gate on capabilities) ---


def test_version_prints_bare_semver(runner):
    result = runner.invoke(app, ["version"])
    assert result.exit_code == 0, result.output
    out = result.stdout.strip()
    assert out == running_servers.__version__
    assert out.count(".") == 2  # X.Y.Z, no rich markup


def test_check_port_conflict_in_other_directory_is_reported(
    runner, monkeypatch, tmp_path
):
    """When --port is held by a server in a DIFFERENT directory, `check` must
    surface that cross-directory conflict — the actual reason a new server
    can't bind and stale content keeps being served. Regression for the
    stale-jekyll-on-:4000 confusion where the failure message said only
    "no server here" and gave no hint the port was occupied elsewhere.
    """
    target = tmp_path / "target"
    target.mkdir()
    other = tmp_path / "other"
    other.mkdir()
    _patch_adapter(
        monkeypatch,
        [
            {
                "port": 4000,
                "pid": 100,
                "cwd": str(other),
                "name": "bundle",
                "cmdline": "jekyll serve --port 4000",
            }
        ],
    )
    result = runner.invoke(app, ["check", str(target), "--port", "4000"])
    assert result.exit_code != 0, result.output
    # The conflicting holder's directory must appear so the caller understands
    # why their server won't start on this port. Rich wraps long paths at the
    # terminal width, so compare against the unwrapped output.
    assert str(other) in result.output.replace("\n", ""), result.output
    assert "4000" in result.output, result.output


def test_check_port_match_in_target_dir_does_not_warn_conflict(
    runner, monkeypatch, tmp_path
):
    """A matching server in the SAME directory is success, not a conflict —
    the cross-directory warning must not fire."""
    _patch_adapter(
        monkeypatch,
        [
            {
                "port": 4000,
                "pid": 100,
                "cwd": str(tmp_path),
                "name": "bundle",
                "cmdline": "jekyll serve --port 4000",
            }
        ],
    )
    result = runner.invoke(app, ["check", str(tmp_path), "--port", "4000"])
    assert result.exit_code == 0, result.output
    assert "conflict" not in result.output.lower(), result.output


# --- MacOSAdapter: one reading of the machine, however many ports ---

# What lsof and ps printed on a Mac for three `python3 -m http.server`, each
# started by its own `sh`; only the folder the sites sit in is renamed. The
# server on :4732 runs in "/" while its shell sits in "my notes".
LSOF_LISTEN = [
    "p69169\nf3\nn127.0.0.1:4731\n",
    "p69204\nf3\nn127.0.0.1:4732\n",
    "p69268\nf3\nn127.0.0.1:4733\n",
]
LSOF_CWD = """\
p69087
fcwd
n/sites/blog
p69159
fcwd
n/sites/my notes
p69169
fcwd
n/sites/blog
p69188
fcwd
n/sites/blog
p69204
fcwd
n/
p69268
fcwd
n/sites/blog
"""
PYTHON = (
    "/opt/homebrew/Cellar/python@3.15/3.15.3/Frameworks/Python.framework/"
    "Versions/3.15/Resources/Python.app/Contents/MacOS/Python"
)
PS_NAMES = f"""\
69087 68956 sh
69159 68956 sh
69169 69087 {PYTHON}
69188 68956 sh
69204 69159 {PYTHON}
69268 69188 {PYTHON}
"""
PS_ARGS = f"""\
69087 sh -c python3 -m http.server --bind 127.0.0.1 4731 & wait
69159 sh -c (cd / && exec python3 -m http.server --bind 127.0.0.1 4732) & wait
69169 {PYTHON} -m http.server --bind 127.0.0.1 4731
69188 sh -c python3 -m http.server --bind 127.0.0.1 4733 & wait
69204 {PYTHON} -m http.server --bind 127.0.0.1 4732
69268 {PYTHON} -m http.server --bind 127.0.0.1 4733
"""


@pytest.fixture
def mac(monkeypatch):
    """A Mac answering from the recording: mac(n) has its first n servers
    listening and returns the list that collects the programs started."""

    def listening(count: int) -> list[str]:
        started: list[str] = []

        def run(command, **_):
            started.append(command[0])
            if command[0] == "lsof":
                out = LSOF_CWD if "cwd" in command else "".join(LSOF_LISTEN[:count])
            else:
                out = PS_ARGS if "args" in " ".join(command) else PS_NAMES
            return subprocess.CompletedProcess(command, 0, stdout=out, stderr="")

        monkeypatch.setattr(running_servers.subprocess, "run", run)
        return started

    return listening


def test_mac_programs_started_do_not_grow_with_ports(mac):
    """`just serve` waited up to a minute to choose a port on a Mac with 70
    listening ports, because lsof and ps were started for each of them."""

    def programs_started(ports: int) -> list[str]:
        started = mac(ports)
        # The first port is taken, so this also looks up who holds it.
        plan = ServerFinder(MacOSAdapter()).plan_run(Path("/elsewhere"), http=4731)
        assert plan["http"] == 4731 + ports
        assert plan["http_owner"] == "/sites/blog"
        return sorted(started)

    assert programs_started(ports=3) == programs_started(ports=1)


def test_mac_servers_keep_their_answers(mac):
    """Reading everything at once must give the answers that asking about each
    process gave: whole command lines, and a server sitting in "/" placed in
    its parent's folder."""
    mac(3)
    servers = ServerFinder(MacOSAdapter()).find_servers()
    assert [(s["port"], s["pid"], s["directory"]) for s in servers] == [
        (4731, 69169, "/sites/blog"),
        (4732, 69204, "/sites/my notes"),
        (4733, 69268, "/sites/blog"),
    ]
    assert servers[1]["process"] == PYTHON
    assert servers[1]["cmdline"] == f"{PYTHON} -m http.server --bind 127.0.0.1 4732"
    assert servers[1]["tree"] == [
        {
            "pid": 69204,
            "name": PYTHON,
            "cmdline": f"{PYTHON} -m http.server --bind 127.0.0.1 4732",
        },
        {
            "pid": 69159,
            "name": "sh",
            "cmdline": "sh -c (cd / && exec python3 -m http.server "
            "--bind 127.0.0.1 4732) & wait",
        },
    ]


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-v"]))
