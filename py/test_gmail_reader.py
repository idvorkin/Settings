#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.13"
# dependencies = [
#     "typer",
#     "rich",
#     "pydantic",
#     "google-api-python-client",
#     "google-auth-httplib2",
#     "google-auth-oauthlib",
#     "questionary",
#     "requests",
#     "pytest",
# ]
# ///
"""Tests for gmail_reader.py's PDF saving."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from gmail_reader import save_pdf


def test_a_second_export_with_the_same_subject_keeps_the_first(tmp_path: Path) -> None:
    target = tmp_path / "2026.1.2.pdf"
    assert save_pdf(b"%PDF new", target, "aaaaaaaabbbb") == target
    older = save_pdf(b"%PDF old", target, "ccccccccdddd")
    assert older == tmp_path / "2026.1.2-cccccccc.pdf"
    assert target.read_bytes() == b"%PDF new"
    assert older.read_bytes() == b"%PDF old"


def test_the_same_pdf_again_makes_no_copy(tmp_path: Path) -> None:
    target = tmp_path / "a.pdf"
    save_pdf(b"%PDF x", target, "1")
    assert save_pdf(b"%PDF x", target, "1") == target
    assert [p.name for p in tmp_path.iterdir()] == ["a.pdf"]


def test_an_error_page_never_replaces_a_pdf(tmp_path: Path) -> None:
    target = tmp_path / "a.pdf"
    target.write_bytes(b"%PDF good")
    with pytest.raises(ValueError, match="expired"):
        save_pdf(b"<html>expired</html>", target, "1")
    assert target.read_bytes() == b"%PDF good"


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-v", *sys.argv[1:]]))
