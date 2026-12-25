#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.13"
# dependencies = ["pytest"]
# ///
"""Tests for the shared git config and the shell snippets that write or commit things."""

import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
GITCONFIG = ROOT / "shared/gitconfig"


class Sandbox:
    """A scratch HOME whose ~/.gitconfig links to a copy of the shared one."""

    def __init__(self, home: Path) -> None:
        self.home = home
        self.shared = home / "shared-gitconfig"
        self.shared.write_text(GITCONFIG.read_text())
        (home / ".gitconfig").symlink_to(self.shared)
        self.env = {
            "HOME": str(home),
            "PATH": os.environ["PATH"],
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_TERMINAL_PROMPT": "0",
        }

    def run(self, *cmd: str, cwd: Path | None = None, **kwargs) -> str:
        return subprocess.run(
            cmd,
            cwd=cwd or self.home,
            env=self.env,
            check=True,
            text=True,
            stdout=subprocess.PIPE,
            **kwargs,
        ).stdout

    def commit(self, repo: Path, name: str) -> None:
        (repo / name).write_text(name)
        self.run("git", "add", name, cwd=repo)
        self.run("git", "commit", "-qm", name, cwd=repo)


@pytest.fixture
def box(tmp_path: Path) -> Sandbox:
    return Sandbox(tmp_path)


@pytest.fixture
def repo(box: Sandbox) -> Path:
    origin, clone = box.home / "origin", box.home / "clone"
    box.run("git", "init", "-q", str(origin))
    box.commit(origin, "first")
    box.run("git", "clone", "-q", str(origin), str(clone))
    return clone


def test_fetch_keeps_a_local_backup_tag(box: Sandbox, repo: Path) -> None:
    box.run("git", "tag", "backup", cwd=repo)
    box.run("git", "fetch", "-q", cwd=repo)
    assert box.run("git", "tag", cwd=repo).split() == ["backup"]


def test_rebase_leaves_a_backup_branch_where_it_was(box: Sandbox, repo: Path) -> None:
    box.commit(repo, "mine")
    box.run("git", "branch", "backup", cwd=repo)
    before = box.run("git", "rev-parse", "backup", cwd=repo)
    box.commit(repo, "more")
    box.commit(box.home / "origin", "theirs")
    box.run("git", "pull", "-q", cwd=repo)
    assert box.run("git", "rev-parse", "backup", cwd=repo) == before


def test_container_prompt_stores_no_token(box: Sandbox) -> None:
    box.env["GH_TOKEN"] = "fake-secret"
    script = ROOT / "claude-docker/container-prompt.sh"
    for _ in range(2):  # every new shell runs it
        box.run("bash", str(script))
    assert box.shared.read_text() == GITCONFIG.read_text()
    local = (box.home / ".gitconfig.local").read_text()
    assert "fake-secret" not in local
    assert local.count("helper =") == 1
    answer = box.run(
        "git", "credential", "fill", input="protocol=https\nhost=github.com\n\n"
    )
    assert "password=fake-secret" in answer.splitlines()


@pytest.mark.parametrize("unstaged_edit", [False, True])
def test_precommit_update_commits_only_the_config(
    box: Sandbox, repo: Path, unstaged_edit: bool
) -> None:
    source = (ROOT / "shared/zsh_include.sh").read_text()
    function = re.search(r"^precommit-update-dir\(\) \{\n.*?^\}\n", source, re.M | re.S)
    assert function
    bin_dir = box.home / "bin"
    bin_dir.mkdir()
    fake = bin_dir / "pre-commit"
    fake.write_text("#!/bin/sh\necho updated > .pre-commit-config.yaml\n")
    fake.chmod(0o755)
    box.env["PATH"] = f"{bin_dir}:{box.env['PATH']}"
    box.commit(repo, ".pre-commit-config.yaml")
    (repo / "half-done").write_text("wip")
    box.run("git", "add", "half-done", cwd=repo)
    if unstaged_edit:
        (repo / "first").write_text("edited")

    box.run("bash", "-c", f"{function[0]}\nprecommit-update-dir .", cwd=repo)

    committed = box.run("git", "show", "--name-only", "--format=", cwd=repo)
    assert committed.split() == [".pre-commit-config.yaml"]
    status = box.run("git", "status", "--porcelain", cwd=repo)
    assert status.splitlines() == [" M first"] * unstaged_edit + ["A  half-done"]


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-v", *sys.argv[1:]]))
