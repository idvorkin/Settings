#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["typer", "rich", "docker", "pytest"]
# ///
"""Tests for claude-docker.py: what a new container is given. Starts no container."""

import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
import typer

spec = importlib.util.spec_from_file_location(
    "claude_docker", Path(__file__).with_name("claude-docker.py")
)
assert spec and spec.loader
claude_docker = importlib.util.module_from_spec(spec)
spec.loader.exec_module(claude_docker)


@pytest.fixture
def manager(monkeypatch, tmp_path):
    (tmp_path / "project").mkdir()
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.chdir(tmp_path / "project")
    manager = claude_docker.DockerManager.__new__(claude_docker.DockerManager)
    manager.client = MagicMock()
    manager.state = MagicMock()
    return manager


@pytest.mark.parametrize("where", ["home", "/"])
def test_refuses_to_mount_home_or_root(manager, monkeypatch, tmp_path, where):
    monkeypatch.chdir(tmp_path if where == "home" else where)
    with pytest.raises(typer.Exit):
        manager.build_volume_mounts("C-1")


def test_docker_command_hides_values_and_binds_locally(manager, monkeypatch, capsys):
    ran = []

    def fake_run(cmd, **kwargs):
        ran.append((cmd, kwargs))
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(claude_docker.subprocess, "run", fake_run)
    monkeypatch.setattr(claude_docker.time, "sleep", lambda _: None)
    monkeypatch.setattr(manager, "get_container_status", lambda _: "not found")
    monkeypatch.setattr(manager, "_attach_to_tmux", lambda _: None)
    monkeypatch.setenv("GH_TOKEN", "fake-secret")
    manager.create_container("image")

    cmd, kwargs = next((c, k) for c, k in ran if c[:2] == ["docker", "run"])
    assert not any("fake-secret" in part for part in cmd)
    assert "GH_TOKEN" in cmd
    assert kwargs["env"]["GH_TOKEN"] == "fake-secret"
    ports = [cmd[i + 1] for i, part in enumerate(cmd) if part == "-p"]
    assert len(ports) == 2 and all(p.startswith("127.0.0.1:") for p in ports)
    assert "/ro_host/project" in capsys.readouterr().out


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-v", *sys.argv[1:]]))
