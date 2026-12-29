#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.13"
# dependencies = ["pytest"]
# ///
"""Tests for shared/settings-git-hooks/post-merge, run by git on real merges.

Igor's plan: it acts only in the main checkout, only when py/pyproject.toml or
rust/ changed, and never puts rmux_helper on a Mac that lacks it.
"""

import os
import subprocess
import sys
from pathlib import Path

import pytest

HOOK = Path(__file__).resolve().parent.parent / "shared/settings-git-hooks/post-merge"


class Checkout:
    """A repository with the hook linked, and a `just` that only records its recipe."""

    def __init__(self, home: Path) -> None:
        self.home = home
        self.main = home / "settings"
        self.just_log = home / "just.log"
        self.env = {
            "HOME": str(home),
            "PATH": f"{home}/bin:{os.environ['PATH']}",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_AUTHOR_NAME": "t",
            "GIT_AUTHOR_EMAIL": "t@example.com",
            "GIT_COMMITTER_NAME": "t",
            "GIT_COMMITTER_EMAIL": "t@example.com",
        }
        self.program("bin/just", 'echo "$PWD: $1" >> "$HOME/just.log"')
        self.main.mkdir()
        self.git("init", "-q", "-b", "main")
        self.git("commit", "-q", "--allow-empty", "-m", "start")
        (self.main / ".git/hooks").mkdir(exist_ok=True)
        (self.main / ".git/hooks/post-merge").symlink_to(HOOK)

    def program(self, name: str, body: str) -> None:
        path = self.home / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"#!/bin/sh\n{body}\n")
        path.chmod(0o755)

    def git(self, *args: str, cwd: Path | None = None) -> None:
        cmd = ["git", *args]
        subprocess.run(cmd, cwd=cwd or self.main, env=self.env, check=True)

    def branch_changing(self, *files: str) -> None:
        self.git("switch", "-q", "-c", "change")
        for name in files:
            path = self.main / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("changed")
            self.git("add", name)
        self.git("commit", "-q", "-m", "change")
        self.git("switch", "-q", "main")

    def merge(self, *flags: str, cwd: Path | None = None) -> list[str]:
        """Merge the branch; the recipes run, each with the folder it ran in."""
        self.git("merge", "-q", *flags, "change", cwd=cwd)
        return self.just_log.read_text().splitlines() if self.just_log.exists() else []


@pytest.fixture
def checkout(tmp_path: Path) -> Checkout:
    # resolve(): macOS's temp folder is behind a link, and $PWD comes back without it
    return Checkout(tmp_path.resolve())


@pytest.mark.parametrize("flags", [["--ff-only"], ["--no-ff", "--no-edit"]])
def test_only_a_merge_in_the_main_checkout_rebuilds(checkout, flags):
    checkout.program(".cargo/bin/rmux_helper", "")
    checkout.branch_changing("py/pyproject.toml", "rust/tmux_helper/src/main.rs")
    worktree = checkout.home / "worktree"
    checkout.git("worktree", "add", "-q", "-b", "agent", str(worktree), "main")

    assert checkout.merge(*flags, cwd=worktree) == []
    assert checkout.merge(*flags) == [
        f"{checkout.main}: global-install",
        f"{checkout.main}: rinstall",
    ]


def test_other_python_edits_rebuild_nothing(checkout):
    checkout.program(".cargo/bin/rmux_helper", "")
    checkout.branch_changing("py/y.py", "py/pyproject.toml.md", "docs/rust/a.md")
    assert checkout.merge() == []


def test_rmux_helper_is_not_added_to_a_mac_without_it(checkout):
    checkout.branch_changing("rust/tmux_helper/src/main.rs")
    assert checkout.merge() == []


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-v"]))
