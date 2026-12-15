# SPDX-FileCopyrightText: 2015-2019 CERN.
# SPDX-License-Identifier: MIT

"""Storage module tests."""

import pytest

from invenio_files_rest.helpers import (
    content_disposition_filenames,
    make_path,
    sanitize_mimetype,
)


@pytest.mark.parametrize(
    "mimetype,filename,expected",
    [
        # Whitelisted
        ("image/png", None, "image/png"),
        ("image/webp", None, "image/webp"),
        ("image/avif", None, "image/avif"),
        ("audio/x-wav", None, "audio/x-wav"),
        ("audio/x-flac", None, "audio/x-flac"),
        ("video/mp4", None, "video/mp4"),
        ("video/webm", None, "video/webm"),
        ("text/plain", None, "text/plain"),
        # Rendered or scriptable types become text/plain
        ("text/html", None, "text/plain"),
        ("application/xhtml+xml", None, "text/plain"),
        ("image/svg+xml", None, "text/plain"),
        ("application/javascript", None, "text/plain"),
        ("text/javascript", None, "text/plain"),
        ("text/css", None, "text/plain"),
        ("text/xml", None, "text/plain"),
        ("application/xml", None, "text/plain"),
        ("application/rss+xml", None, "text/plain"),
        ("application/json", None, "text/plain"),
        ("application/ld+json", None, "text/plain"),
        ("application/geo+json", None, "text/plain"),
        ("application/yaml", None, "text/plain"),
        ("text/markdown", None, "text/plain"),
        ("text/x-python", None, "text/plain"),
        ("text/tab-separated-values", None, "text/plain"),
        ("application/x-tex", None, "text/plain"),
        ("application/x-sh", None, "text/plain"),
        # Parameters and case are normalized
        ("IMAGE/PNG", None, "image/png"),
        ("image/png; foo=bar", None, "image/png"),
        ("TEXT/HTML", None, "text/plain"),
        ("text/html;charset=utf-8", None, "text/plain"),
        # README files
        (None, "README", "text/plain"),
        ("application/octet-stream", "ReadMe", "text/plain"),
        # Everything else
        ("application/pdf", None, "application/octet-stream"),
        ("application/wasm", None, "application/octet-stream"),
        ("application/zip", None, "application/octet-stream"),
        ("application/octet-stream", "data.bin", "application/octet-stream"),
        ("foo/bar", None, "application/octet-stream"),
        ("", None, "application/octet-stream"),
        (None, None, "application/octet-stream"),
    ],
)
def test_sanitize_mimetype(mimetype, filename, expected):
    """Test MIME type sanitization."""
    assert sanitize_mimetype(mimetype, filename=filename) == expected


@pytest.mark.parametrize(
    "filename, expected",
    [
        ("data.csv", {"filename": "data.csv"}),
        ("a\tb\r\nc.txt", {"filename": "abc.txt"}),
        ("nul\x00\x7f.txt", {"filename": "nul.txt"}),
        ("\x01\x02", {}),
        (
            "Va\x1alitila \u00e4.png",
            {"filename": "Valitila a.png", "filename*": "UTF-8''Valitila%20%C3%A4.png"},
        ),
        (
            "\u017c\u00f3\u0142\u0107.dat",
            {"filename": "zoc.dat", "filename*": "UTF-8''%C5%BC%C3%B3%C5%82%C4%87.dat"},
        ),
    ],
)
def test_content_disposition_filenames(filename, expected):
    """Test the Content-Disposition filename parameters."""
    assert content_disposition_filenames(filename) == expected


def test_make_path():
    """Test path for files."""
    myid = "deadbeef-dead-dead-dead-deaddeafbeef"
    base = "/base"
    f = "data"

    assert (
        make_path(base, myid, f, 1, 1)
        == "/base/d/eadbeef-dead-dead-dead-deaddeafbeef/data"
    )
    assert (
        make_path(base, myid, f, 3, 1)
        == "/base/d/e/a/dbeef-dead-dead-dead-deaddeafbeef/data"
    )
    assert (
        make_path(base, myid, f, 1, 3)
        == "/base/dea/dbeef-dead-dead-dead-deaddeafbeef/data"
    )
    assert (
        make_path(base, myid, f, 2, 2)
        == "/base/de/ad/beef-dead-dead-dead-deaddeafbeef/data"
    )

    pytest.raises(AssertionError, make_path, base, myid, f, 1, 50)
    pytest.raises(AssertionError, make_path, base, myid, f, 50, 1)
    pytest.raises(AssertionError, make_path, base, myid, f, 50, 50)
