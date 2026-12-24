#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.13"
# dependencies = ["pytest", "typer"]
# ///
"""Tests for the commands that vim, tmux and zsh config files run."""

import re
import shlex
import sys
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


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-v"]))
