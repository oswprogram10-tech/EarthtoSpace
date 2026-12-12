"""Offline downloader integrity checks. Never require upstream availability."""

import hashlib
from pathlib import Path

import pytest

from .acquire import acquire


def record(data):
    return dict(
        download_url="https://echo.jpl.nasa.gov/example.obj",
        original_format="OBJ",
        size_bytes=len(data),
        original_sha256=hashlib.sha256(data).hexdigest(),
    )


def test_cache(tmp_path: Path):
    obj = tmp_path / "test.obj"
    data = b"v 1 2 3\n"
    row = record(data)
    with pytest.raises(FileNotFoundError):
        acquire(row, obj, True)
    obj.write_bytes(data)
    assert acquire(row, obj, True) == "verified"
    obj.write_bytes(b"v 1 2 4\n")
    with pytest.raises(ValueError, match="SHA-256"):
        acquire(row, obj, False)
    assert obj.read_bytes() == b"v 1 2 4\n"


def test_no_html_or_unknown_source(tmp_path: Path):
    obj = tmp_path / "test.obj"
    html = b"<html>Error</html>"
    obj.write_bytes(html)
    with pytest.raises(ValueError, match="expected vertex"):
        acquire(record(html), obj, True)
    with pytest.raises(ValueError, match="unapproved"):
        acquire(
            dict(record(html), download_url="file:///invalid"), tmp_path / "bad", False
        )
