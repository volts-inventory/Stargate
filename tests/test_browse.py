"""Tests for the browse subcommand and module."""
import os
from contextlib import redirect_stdout
from io import StringIO

from stargate import browse, cli, manifest, tags as tags_mod


def _seed(mp, count=2):
    shas = []
    for i in range(count):
        sha = f"{i:040x}"
        manifest.append(mp, {
            "source": f"doc-{i}.pdf",
            "renamed": f"Renamed-{i}.pdf",
            "sha1": sha,
            "category": "memo",
            "model": "test-model",
            "status": "ok",
        })
        shas.append(sha)
    return shas


def test_render_includes_every_row(tmp_path):
    mp = str(tmp_path / "m.csv")
    _seed(mp)
    page = browse.render(mp)
    assert "doc-0.pdf" in page
    assert "doc-1.pdf" in page
    assert "Renamed-1.pdf" in page
    assert page.startswith("<!doctype html>")


def test_render_escapes_html_metacharacters(tmp_path):
    mp = str(tmp_path / "m.csv")
    manifest.append(mp, {
        "source": "<script>alert(1)</script>.pdf",
        "renamed": "safe.pdf", "sha1": "a" * 40,
        "model": "m", "status": "ok",
    })
    page = browse.render(mp)
    assert "<script>alert(1)</script>.pdf" not in page
    assert "&lt;script&gt;" in page


def test_render_includes_tags_when_present(tmp_path):
    mp = str(tmp_path / "m.csv")
    shas = _seed(mp, count=1)
    tags_file = str(tmp_path / "tags.csv")
    tags_mod.add(tags_file, shas[0], ["redacted"])
    page = browse.render(mp, tags_path=tags_file)
    assert "redacted" in page


def test_render_empty_manifest_still_valid(tmp_path):
    page = browse.render(str(tmp_path / "missing.csv"))
    assert "0 document" in page
    assert "<table>" in page


def test_browse_cli_writes_file(tmp_path):
    mp = str(tmp_path / "m.csv")
    _seed(mp)
    target = str(tmp_path / "page.html")
    rc = cli.main(["browse", "--manifest", mp, "-o", target])
    assert rc == 0
    body = open(target, encoding="utf-8").read()
    assert "doc-0.pdf" in body


def test_browse_cli_writes_to_stdout(tmp_path):
    mp = str(tmp_path / "m.csv")
    _seed(mp, count=1)
    buf = StringIO()
    with redirect_stdout(buf):
        rc = cli.main(["browse", "--manifest", mp, "-o", "-"])
    assert rc == 0
    assert "doc-0.pdf" in buf.getvalue()


# ---------------------------------------------------------------------------
# SEC-3: XSS guard — javascript:/data: URIs must not appear in href
# ---------------------------------------------------------------------------

def _seed_renamed(mp, renamed):
    manifest.append(mp, {
        "source": "orig.pdf",
        "renamed": renamed,
        "sha1": "a" * 40,
        "model": "m",
        "status": "ok",
    })


def test_javascript_uri_not_in_href(tmp_path):
    """A javascript: URI in `renamed` must never appear inside an href."""
    mp = str(tmp_path / "m.csv")
    _seed_renamed(mp, "javascript:alert(1)")
    page = browse.render(mp)
    # The raw scheme must not appear in any href attribute value
    assert 'href="javascript:' not in page
    assert "href=\"javascript:" not in page
    # The text should still be present (html-escaped), so the row is visible
    assert "javascript" in page


def test_data_uri_not_in_href(tmp_path):
    """A data: URI in `renamed` must never appear inside an href."""
    mp = str(tmp_path / "m.csv")
    _seed_renamed(mp, "data:text/html,<script>alert(1)</script>")
    page = browse.render(mp)
    assert 'href="data:' not in page


def test_normal_relative_path_is_linked(tmp_path):
    """An ordinary relative filename must still be rendered as a clickable link."""
    mp = str(tmp_path / "m.csv")
    _seed_renamed(mp, "Renamed-document.pdf")
    page = browse.render(mp)
    assert 'href="Renamed-document.pdf"' in page


def test_is_safe_href_rejects_javascript():
    assert browse._is_safe_href("javascript:alert(1)") is False


def test_is_safe_href_rejects_data():
    assert browse._is_safe_href("data:text/html,foo") is False


def test_is_safe_href_accepts_relative():
    assert browse._is_safe_href("some/path/file.pdf") is True


def test_is_safe_href_accepts_plain_filename():
    assert browse._is_safe_href("renamed.pdf") is True


# ---------------------------------------------------------------------------
# NEW-SEC-2: protocol-relative URLs (//evil.com/...) must not become hrefs
# ---------------------------------------------------------------------------

def test_is_safe_href_rejects_protocol_relative():
    """//evil.com/x has no scheme but is still off-site; must be rejected."""
    assert browse._is_safe_href("//evil.com/x") is False


def test_is_safe_href_rejects_protocol_relative_with_leading_space():
    """Whitespace before // must not bypass the check."""
    assert browse._is_safe_href("  //evil.com/x") is False


def test_protocol_relative_not_linked(tmp_path):
    """A protocol-relative path must not be rendered as a clickable link."""
    mp = str(tmp_path / "m.csv")
    _seed_renamed(mp, "//evil.com/malicious")
    page = browse.render(mp)
    # Must not appear in any href attribute
    assert 'href="//evil.com' not in page
    assert "//evil.com/malicious" not in page or 'href=' not in page
    # The raw value should be html-escaped text (no anchor wrapping it)
    assert "evil.com" in page  # still visible as text


def test_protocol_relative_not_in_href_attribute(tmp_path):
    """Verify the raw string is never the value of an href= attribute."""
    mp = str(tmp_path / "m.csv")
    _seed_renamed(mp, "//evil.com/page")
    page = browse.render(mp)
    assert 'href="//evil.com/page"' not in page


def test_normal_relative_path_still_linked_after_fix(tmp_path):
    """Ensure the protocol-relative fix does not break normal relative paths."""
    mp = str(tmp_path / "m.csv")
    _seed_renamed(mp, "subdir/Renamed-document.pdf")
    page = browse.render(mp)
    assert 'href="subdir/Renamed-document.pdf"' in page
