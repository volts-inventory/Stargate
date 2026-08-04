"""Coverage for the JSON API and the HTTP guards around it.

Most routes are exercised through :class:`stargate.server.Api` directly, which
keeps them fast and readable. The guards -- Host, Origin, token -- only exist at
the HTTP layer, so those tests bring up a real server on an ephemeral port and
talk to it over a socket.
"""
import json
import threading
import urllib.error
import urllib.request
from http import HTTPStatus

import pytest

from stargate import manifest, runs as runs_mod, search, server, tags


@pytest.fixture
def archive(tmp_path):
    """A small finished archive: three renamed docs, one failure, one tag."""
    out = tmp_path / "final"
    out.mkdir()
    rows = [
        {"source": "doc_1.pdf", "renamed": "Remote-Viewing-Report.pdf",
         "sha1": "a" * 40, "category": "Report", "model": "gemma4:e4b", "status": "ok"},
        {"source": "scan-448.pdf", "renamed": "Funding-Memo.pdf",
         "sha1": "b" * 40, "category": "Memo", "model": "gemma4:e4b", "status": "ok"},
        {"source": "0000123.pdf", "renamed": "Field-Cable.pdf",
         "sha1": "c" * 40, "category": "Cable", "model": "gemma4:e4b", "status": "ok"},
    ]
    for row in rows:
        manifest.append(str(tmp_path / "m.csv"), row)
        (out / row["renamed"]).write_bytes(b"%PDF-1.4 fake\n")
    manifest.append(str(tmp_path / "f.csv"), {
        "source": "bad.pdf", "renamed": "", "sha1": "d" * 40,
        "category": "", "model": "gemma4:e4b", "status": "error: ValueError"})

    conn = search.connect(str(tmp_path / "m.index.sqlite3"))
    bodies = ["remote viewing psychic assessment", "budget funding memo", "field cable"]
    for row, body in zip(rows, bodies):
        search.upsert(conn, {**row, "title": row["renamed"], "body": body})
    conn.close()
    tags.add(str(tmp_path / "tags.csv"), "a" * 40, ["starred"])
    return tmp_path


def _cfg(archive, **kw):
    return server.ServerConfig(
        port=0,
        manifest=str(archive / "m.csv"),
        failures=str(archive / "f.csv"),
        output_dir=str(archive / "final"),
        tags_file=str(archive / "tags.csv"),
        **kw,
    )


def _api(archive, **kw):
    return server.Api(_cfg(archive, **kw))


# --- read routes ------------------------------------------------------------

def test_config_reports_paths_and_choices(archive):
    payload = _api(archive).config()
    assert payload["archive_ready"] is True
    assert payload["read_only"] is False
    assert payload["paths"]["manifest"].endswith("m.csv")
    assert "ollama" in payload["choices"]["providers"]
    assert "output_dir" in payload["choices"]["run_options"]


def test_documents_lists_rows_with_tags_and_facets(archive):
    payload = _api(archive).documents({})
    assert payload["total"] == 3
    starred = next(d for d in payload["items"] if d["sha1"].startswith("a"))
    assert starred["tags"] == ["starred"]
    categories = {f["value"] for f in payload["facets"]["categories"]}
    assert categories == {"Report", "Memo", "Cable"}
    assert payload["facets"]["tags"] == [{"value": "starred", "count": 1}]


def test_documents_filters_are_combinable(archive):
    api = _api(archive)
    assert api.documents({"category": ["Memo"]})["total"] == 1
    assert api.documents({"tag": ["starred"]})["total"] == 1
    assert api.documents({"q": ["cable"]})["total"] == 1
    assert api.documents({"status": ["ok"]})["total"] == 3
    assert api.documents({"category": ["Memo"], "tag": ["starred"]})["total"] == 0


def test_documents_sorts_and_pages(archive):
    api = _api(archive)
    desc = api.documents({"sort": ["source"], "order": ["desc"]})
    assert [d["source"] for d in desc["items"]][0] == "scan-448.pdf"
    page = api.documents({"limit": ["2"], "offset": ["2"]})
    assert page["total"] == 3 and len(page["items"]) == 1


def test_documents_rejects_a_bad_limit(archive):
    with pytest.raises(server.ApiError) as exc:
        _api(archive).documents({"limit": ["banana"]})
    assert exc.value.status == HTTPStatus.BAD_REQUEST


def test_document_resolves_by_sha_prefix_or_source(archive):
    api = _api(archive)
    by_sha = api.document("aaaa")
    assert by_sha["source"] == "doc_1.pdf"
    assert by_sha["file_url"] == "/api/files/Remote-Viewing-Report.pdf"
    assert by_sha["exists"] is True
    assert api.document("scan-448.pdf")["sha1"] == "b" * 40


def test_document_404s_for_an_unknown_token(archive):
    with pytest.raises(server.ApiError) as exc:
        _api(archive).document("ffff")
    assert exc.value.status == HTTPStatus.NOT_FOUND


def test_search_returns_ranked_hits_with_tags(archive):
    payload = _api(archive).search({"q": ["remote viewing"]})
    assert payload["total"] == 1
    assert payload["hits"][0]["tags"] == ["starred"]


def test_search_without_a_term_is_empty_not_an_error(archive):
    assert _api(archive).search({})["hits"] == []


def test_stats_counts_the_manifest_and_the_failures(archive):
    report = _api(archive).stats()
    assert report["total"] == 4
    assert report["status"] == {"ok": 3, "failed": 1}
    assert report["tags"] == 1


def test_failures_are_listed_separately(archive):
    payload = _api(archive).failures({})
    assert payload["total"] == 1
    assert payload["items"][0]["source"] == "bad.pdf"


def test_verify_reports_drift_when_sources_are_gone(archive):
    (archive / "in").mkdir()
    report = _api(archive).verify({"input_dir": [str(archive / "in")]})
    assert report["clean"] is False
    assert report["drift"] == 3
    assert len(report["source_missing"]) == 3


def test_verify_requires_a_folder(archive):
    with pytest.raises(server.ApiError) as exc:
        _api(archive).verify({})
    assert exc.value.status == HTTPStatus.BAD_REQUEST


def test_folders_lists_directories_and_counts_pdfs(archive):
    payload = _api(archive).folders({"path": [str(archive)]})
    assert "final" in payload["dirs"]
    assert payload["pdf_count"] == 0
    assert payload["parent"]


# --- tags -------------------------------------------------------------------

def test_tags_can_be_added_and_removed(archive):
    api = _api(archive)
    assert api.add_tag("bbbb", {"tag": "urgent"})["tags"] == ["urgent"]
    assert api.remove_tag("bbbb", "urgent")["tags"] == []


def test_adding_an_empty_tag_is_rejected(archive):
    with pytest.raises(server.ApiError) as exc:
        _api(archive).add_tag("bbbb", {"tag": "   "})
    assert exc.value.status == HTTPStatus.BAD_REQUEST


def test_read_only_mode_refuses_every_mutation(archive):
    api = _api(archive, read_only=True)
    for call in (
        lambda: api.add_tag("aaaa", {"tag": "x"}),
        lambda: api.remove_tag("aaaa", "starred"),
        lambda: api.start_run({"input_dir": str(archive)}),
        lambda: api.cancel_run("run-0001"),
    ):
        with pytest.raises(server.ApiError) as exc:
            call()
        assert exc.value.status == HTTPStatus.FORBIDDEN


# --- file serving -----------------------------------------------------------

def test_file_path_resolves_a_document(archive):
    full = _api(archive).file_path("Remote-Viewing-Report.pdf")
    assert full.endswith("final/Remote-Viewing-Report.pdf")


@pytest.mark.parametrize("rel", [
    "../../../etc/passwd",
    "..%2f..%2fetc%2fpasswd",
    "/etc/passwd",
    "subdir/../../outside.pdf",
])
def test_file_path_refuses_anything_outside_the_output_dir(archive, rel):
    with pytest.raises(server.ApiError) as exc:
        _api(archive).file_path(rel)
    assert exc.value.status in {HTTPStatus.FORBIDDEN, HTTPStatus.BAD_REQUEST,
                                HTTPStatus.NOT_FOUND}


def test_file_path_refuses_a_symlink_pointing_out_of_the_archive(archive):
    # --cas archives are full of symlinks, so the check has to be on the
    # resolved path, not on the text of it.
    secret = archive / "secret.pdf"
    secret.write_bytes(b"%PDF-1.4 secret\n")
    (archive / "final" / "escape.pdf").symlink_to(secret)
    with pytest.raises(server.ApiError) as exc:
        _api(archive).file_path("escape.pdf")
    assert exc.value.status == HTTPStatus.FORBIDDEN


def test_file_path_serves_only_pdfs_and_sidecars(archive):
    (archive / "final" / "notes.txt").write_text("hello")
    with pytest.raises(server.ApiError) as exc:
        _api(archive).file_path("notes.txt")
    assert exc.value.status == HTTPStatus.FORBIDDEN


# --- runs -------------------------------------------------------------------

def test_start_run_rejects_a_folder_that_does_not_exist(archive):
    with pytest.raises(server.ApiError) as exc:
        _api(archive).start_run({"input_dir": str(archive / "nope")})
    assert exc.value.status == HTTPStatus.BAD_REQUEST


def test_start_run_rejects_an_unknown_option(archive):
    with pytest.raises(server.ApiError) as exc:
        _api(archive).start_run({
            "input_dir": str(archive), "options": {"prompt_file": "/etc/passwd"}})
    assert exc.value.status == HTTPStatus.BAD_REQUEST


def test_start_run_pins_the_servers_own_paths(archive):
    started = {}
    manager = runs_mod.RunManager(spawn=lambda argv, cwd: _never_spawned())
    manager.start = lambda input_dir, options, command="import", cwd=None: (
        started.update(options) or _fake_run(input_dir, options))
    api = server.Api(_cfg(archive), manager)
    # A client asking to write elsewhere must not be able to redirect the run.
    api.start_run({"input_dir": str(archive),
                   "options": {"manifest": "/tmp/evil.csv", "output_dir": "/tmp/evil"}})
    assert started["manifest"] == str(archive / "m.csv")
    assert started["failures"] == str(archive / "f.csv")
    assert started["output_dir"] == "/tmp/evil"  # output is the caller's to pick


def test_start_run_conflicts_while_one_is_active(archive):
    class Busy(runs_mod.RunManager):
        def start(self, *a, **kw):
            raise runs_mod.RunBusy("run-0001 is still running")

    api = server.Api(_cfg(archive), Busy())
    with pytest.raises(server.ApiError) as exc:
        api.start_run({"input_dir": str(archive)})
    assert exc.value.status == HTTPStatus.CONFLICT


def test_get_run_404s_for_an_unknown_id(archive):
    with pytest.raises(server.ApiError) as exc:
        _api(archive).get_run("run-9999")
    assert exc.value.status == HTTPStatus.NOT_FOUND


def _never_spawned():  # pragma: no cover - guards against an accidental spawn
    raise AssertionError("no child process should be started in this test")


def _fake_run(input_dir, options):
    return runs_mod.Run("run-0001", ["argv"], input_dir, options)


# --- HTTP layer -------------------------------------------------------------

@pytest.fixture
def live(archive):
    """A real server on an ephemeral loopback port."""
    httpd = server.make_server(_cfg(archive))
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{httpd.server_address[1]}"
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)


def _get(url, **kw):
    with urllib.request.urlopen(urllib.request.Request(url, **kw), timeout=10) as r:
        return r.status, json.loads(r.read().decode("utf-8"))


def test_http_serves_json(live):
    status, payload = _get(f"{live}/api/health")
    assert status == 200 and payload["status"] == "ok"


def test_http_returns_json_errors_not_html(live):
    with pytest.raises(urllib.error.HTTPError) as exc:
        _get(f"{live}/api/nope")
    assert exc.value.code == 404
    assert json.loads(exc.value.read().decode("utf-8"))["error"]


def test_http_rejects_a_rebound_hostname(live):
    # DNS rebinding: an attacker's name resolved to 127.0.0.1 still sends its
    # own Host header, so refusing non-loopback names breaks the attack.
    with pytest.raises(urllib.error.HTTPError) as exc:
        _get(f"{live}/api/health", headers={"Host": "evil.example.com"})
    assert exc.value.code == 403


def test_http_rejects_a_cross_origin_mutation(live):
    request = urllib.request.Request(
        f"{live}/api/documents/aaaa/tags",
        data=b'{"tag": "x"}',
        headers={"Origin": "http://evil.example.com",
                 "Content-Type": "application/json"},
        method="POST",
    )
    with pytest.raises(urllib.error.HTTPError) as exc:
        urllib.request.urlopen(request, timeout=10)
    assert exc.value.code == 403


def test_http_allows_a_same_origin_mutation(live):
    request = urllib.request.Request(
        f"{live}/api/documents/bbbb/tags",
        data=b'{"tag": "reviewed"}',
        headers={"Origin": live, "Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=10) as response:
        assert json.loads(response.read().decode("utf-8"))["tags"] == ["reviewed"]


def test_http_serves_a_pdf_with_defensive_headers(live):
    with urllib.request.urlopen(
            f"{live}/api/files/Remote-Viewing-Report.pdf", timeout=10) as response:
        assert response.status == 200
        assert response.headers["Content-Type"] == "application/pdf"
        assert response.headers["X-Content-Type-Options"] == "nosniff"
        assert "sandbox" in response.headers["Content-Security-Policy"]


def test_http_falls_back_to_the_spa_for_unknown_paths(live):
    with urllib.request.urlopen(f"{live}/documents", timeout=10) as response:
        assert response.status == 200
        assert b"<html" in response.read().lower()


EMITS_ONE_ROW = """
import json
def emit(obj): print(json.dumps(obj), flush=True)
emit({"event": "start", "total": 1, "workers": 1})
emit({"event": "row", "done": 1, "total": 1, "source": "a.pdf",
      "renamed": "A.pdf", "sha1": "aa", "status": "ok"})
emit({"event": "end", "ok": 1, "failed": 0, "dry_run": 0, "total": 1})
"""


def test_http_streams_run_events_as_sse(archive):
    import subprocess
    import sys
    import time

    def spawn(_argv, cwd):
        return subprocess.Popen(
            [sys.executable, "-u", "-c", EMITS_ONE_ROW], cwd=cwd,
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True, bufsize=1, start_new_session=True)

    manager = runs_mod.RunManager(spawn=spawn)
    httpd = server.make_server(_cfg(archive), manager)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        base = f"http://127.0.0.1:{httpd.server_address[1]}"
        run = manager.start(str(archive))
        deadline = time.monotonic() + 15
        while run.active and time.monotonic() < deadline:
            time.sleep(0.02)

        with urllib.request.urlopen(f"{base}/api/runs/{run.id}/events", timeout=15) as r:
            assert r.headers["Content-Type"].startswith("text/event-stream")
            body = r.read().decode("utf-8")
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)

    # The stream replays the run and closes itself on the terminal status.
    assert "event: start" in body
    assert "event: row" in body
    assert "event: status" in body
    payloads = [json.loads(line[len("data: "):]) for line in body.splitlines()
                if line.startswith("data: ")]
    assert payloads[-1]["status"] == runs_mod.DONE


@pytest.fixture
def guarded(archive):
    httpd = server.make_server(_cfg(archive, token="s3cret"))
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{httpd.server_address[1]}"
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)


def test_token_is_required_when_configured(guarded):
    with pytest.raises(urllib.error.HTTPError) as exc:
        _get(f"{guarded}/api/health")
    assert exc.value.code == 401


def test_token_accepted_as_a_bearer_header(guarded):
    status, _ = _get(f"{guarded}/api/health",
                     headers={"Authorization": "Bearer s3cret"})
    assert status == 200


def test_token_accepted_in_the_query_string(guarded):
    # EventSource cannot set headers, so the SSE route needs this path.
    status, _ = _get(f"{guarded}/api/health?token=s3cret")
    assert status == 200


def test_a_wrong_token_is_rejected(guarded):
    with pytest.raises(urllib.error.HTTPError) as exc:
        _get(f"{guarded}/api/health?token=nope")
    assert exc.value.code == 401


def test_the_app_shell_is_served_without_a_token(guarded):
    # A browser cannot put a header on the <script> request for the bundle, so
    # gating static assets would leave a tokenised server unable to load its UI.
    with urllib.request.urlopen(f"{guarded}/", timeout=10) as response:
        assert response.status == 200
        assert b"<html" in response.read().lower()


def test_documents_still_need_the_token(guarded):
    with pytest.raises(urllib.error.HTTPError) as exc:
        urllib.request.urlopen(f"{guarded}/api/files/Remote-Viewing-Report.pdf", timeout=10)
    assert exc.value.code == 401
