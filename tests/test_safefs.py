from pathlib import Path

import pytest

from gauntlet.safefs import inside, read_text


def test_inside_accepts_nested_paths(tmp_path: Path) -> None:
    (tmp_path / "a").mkdir()
    (tmp_path / "a" / "b.py").write_text("x")
    assert inside(tmp_path, "a/b.py") == (tmp_path / "a" / "b.py").resolve()


@pytest.mark.parametrize("rel", ["../outside.py", "a/../../outside.py", "/etc/passwd"])
def test_inside_rejects_escapes(tmp_path: Path, rel: str) -> None:
    with pytest.raises(ValueError, match="escapes the project root"):
        inside(tmp_path, rel)


def test_inside_rejects_symlinks_that_leave_the_root(tmp_path: Path) -> None:
    root, outside = tmp_path / "root", tmp_path / "outside.py"
    root.mkdir()
    outside.write_text("x")
    (root / "link.py").symlink_to(outside)
    with pytest.raises(ValueError, match="escapes the project root"):
        inside(root, "link.py")


def test_inside_allows_symlinks_that_stay_inside(tmp_path: Path) -> None:
    (tmp_path / "real.py").write_text("x")
    (tmp_path / "link.py").symlink_to(tmp_path / "real.py")
    assert inside(tmp_path, "link.py") == (tmp_path / "real.py").resolve()


def test_read_text_enforces_the_size_limit(tmp_path: Path) -> None:
    path = tmp_path / "big.txt"
    path.write_text("x" * 11)
    assert read_text(path, 11) == "x" * 11
    with pytest.raises(ValueError, match="over the 10 byte limit"):
        read_text(path, 10)


def test_read_text_rejects_undecodable_files(tmp_path: Path) -> None:
    path = tmp_path / "bin.py"
    path.write_bytes(b"\xff\xfe\x00")
    with pytest.raises(ValueError, match="not valid UTF-8"):
        read_text(path, 100)


@pytest.mark.parametrize(
    "cookie", ["", "# coding: utf-8\n", "# -*- coding: UTF8 -*-\n", "#!/bin/python\n# coding=utf_8\n"]
)
def test_utf8_source_is_read_as_python_reads_it(tmp_path: Path, cookie: str) -> None:
    path = tmp_path / "a.py"
    path.write_bytes(cookie.encode() + "x = 'é'\r\ny = 1\rz = 2\n".encode())
    assert read_text(path, 1000) == cookie + "x = 'é'\ny = 1\nz = 2\n"


def test_a_byte_order_mark_is_not_part_of_the_source(tmp_path: Path) -> None:
    path = tmp_path / "a.py"
    path.write_bytes(b"\xef\xbb\xbfx = 1\n")
    assert read_text(path, 1000) == "x = 1\n"


@pytest.mark.parametrize(
    "head", [b"# coding: utf-7\n", b"#!x\n# vim: set fileencoding=raw_unicode_escape :\n", b"# coding: latin-1\n",
             b"# coding: no-such-codec\n", b"\xef\xbb\xbf# coding: latin-1\n"],
)  # fmt: skip
def test_any_other_declared_encoding_is_refused(tmp_path: Path, head: bytes) -> None:
    path = tmp_path / "a.py"
    path.write_bytes(head + b"x = 1\n")
    with pytest.raises(ValueError, match=r"a\.py is not valid UTF-8, or declares another encoding$"):
        read_text(path, 1000)


def test_bad_bytes_below_the_first_lines_are_refused_too(tmp_path: Path) -> None:
    path = tmp_path / "a.py"
    path.write_bytes(b"x = 1\ny = 2\nz = '\xff'\n")
    with pytest.raises(ValueError, match="not valid UTF-8"):
        read_text(path, 1000)


@pytest.mark.parametrize("newline", [b"\r", b"\r\n"])
@pytest.mark.parametrize("start", [b"", b"#!x", b"\xef\xbb\xbf"])
def test_an_encoding_is_seen_whatever_ends_the_line_before_it(tmp_path: Path, start: bytes, newline: bytes) -> None:
    path = tmp_path / "a.py"
    path.write_bytes(start + newline + b"# coding: utf-7\n# +AAo-hidden = 1+AAo-\n")
    with pytest.raises(ValueError, match="declares another encoding"):
        read_text(path, 1000)


def test_python_does_run_what_such_a_source_hides() -> None:
    namespace: dict[str, object] = {}
    exec(compile(b"\r# coding: utf-7\n# +AAo-hidden = 1+AAo-\n", "a.py", "exec"), namespace)
    assert namespace["hidden"] == 1
