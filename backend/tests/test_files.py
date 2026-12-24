"""Writes inside Argos's folders never go through a link (files.py)."""

from pathlib import Path

import pytest

from argos.files import replace_with, write_new


def test_writes_never_follow_a_link(tmp_path: Path) -> None:
    victim = tmp_path / "victim"
    victim.write_text("mine")
    link = tmp_path / "link"
    link.symlink_to(victim)
    with pytest.raises(FileExistsError):
        write_new(link, b"x")
    replace_with(link, b"new")  # the link itself is replaced
    assert victim.read_text() == "mine" and link.read_bytes() == b"new"
    assert not link.is_symlink()
    assert sorted(p.name for p in tmp_path.iterdir()) == ["link", "victim"]  # no leftovers
