#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.13"
# dependencies = ["pytest", "typer", "rich", "pydantic"]
# ///
"""Tests for chop.py"""

import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
import chop


def git(repo: Path, *args: str) -> str:
    identity = ["-c", "user.name=t", "-c", "user.email=t@example.com"]
    return subprocess.run(
        ["git", "-C", str(repo), *identity, *args],
        check=True,
        text=True,
        stdout=subprocess.PIPE,
    ).stdout


def test_add_to_git_works_in_a_linked_worktree(tmp_path: Path) -> None:
    main, linked = tmp_path / "main", tmp_path / "linked"
    main.mkdir()
    git(main, "init", "-q")
    git(main, "commit", "-q", "--allow-empty", "--no-verify", "-m", "start")
    git(main, "worktree", "add", "-q", str(linked))
    (linked / "log.md").write_text("hi")
    chop._add_to_git(linked, linked / "log.md")
    assert git(linked, "diff", "--cached", "--name-only").strip() == "log.md"


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-v"]))
