"""`filecache.on_mtime`: the one cache in front of every hand-edited TOML file."""

from __future__ import annotations

import os

import pytest

from dashboard import filecache


def counting(tmp_path):
    reads: list[str] = []

    def load(path):
        reads.append(path.name)
        if not path.exists():
            return None
        text = path.read_text(encoding="utf-8")
        if text == "bad":
            raise ValueError("malformed")
        return text

    return filecache.on_mtime(load), reads


def test_an_unchanged_file_is_read_once(tmp_path) -> None:
    read, reads = counting(tmp_path)
    path = tmp_path / "a.toml"
    path.write_text("one", encoding="utf-8")
    assert read(path) == read(path) == "one"
    assert reads == ["a.toml"]


def test_an_edit_is_read_on_the_next_call(tmp_path) -> None:
    read, _ = counting(tmp_path)
    path = tmp_path / "a.toml"
    path.write_text("one", encoding="utf-8")
    assert read(path) == "one"
    path.write_text("two", encoding="utf-8")
    # Pinned forward rather than left to the clock: two writes inside one
    # filesystem tick can share an mtime.
    stamp = path.stat().st_mtime + 5
    os.utime(path, (stamp, stamp))
    assert read(path) == "two"


def test_another_path_is_another_read(tmp_path) -> None:
    read, reads = counting(tmp_path)
    for name in ("a.toml", "b.toml"):
        (tmp_path / name).write_text(name, encoding="utf-8")
    assert read(tmp_path / "a.toml") == "a.toml"
    assert read(tmp_path / "b.toml") == "b.toml"
    assert reads == ["a.toml", "b.toml"]


def test_absent_is_whatever_the_loader_says(tmp_path) -> None:
    read, _ = counting(tmp_path)
    assert read(tmp_path / "absent.toml") is None


def test_a_failed_read_is_not_cached(tmp_path) -> None:
    read, reads = counting(tmp_path)
    path = tmp_path / "a.toml"
    path.write_text("bad", encoding="utf-8")
    for _ in range(2):
        with pytest.raises(ValueError, match="malformed"):
            read(path)
    assert reads == ["a.toml", "a.toml"]
