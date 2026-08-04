"""Coverage for the session login that fronts ``stargate serve``.

The login only exists at the HTTP layer -- cookies, a gated bundle, a rate
limiter keyed on the client address -- so every test here talks to a real
server over a socket rather than poking :class:`~stargate.server.Api`.

``auth`` keeps process-global state (the enabled flag, the failure counters,
and the path to auth.json), so each test drives it through the same entry
points ``serve`` uses and the fixture resets it afterwards.
"""
import json
import threading
import urllib.error
import urllib.request

import pytest

from stargate import auth, manifest, server


@pytest.fixture
def archive(tmp_path):
    """The smallest archive the server will start against."""
    manifest.append(str(tmp_path / "m.csv"), {
        "source": "doc_1.pdf", "renamed": "Report.pdf", "sha1": "a" * 40,
        "category": "Report", "model": "gemma4:e4b", "status": "ok"})
    out = tmp_path / "final"
    out.mkdir()
    (out / "Report.pdf").write_bytes(b"%PDF-1.4 fake\n")
    return tmp_path


@pytest.fixture
def bundle(tmp_path):
    """A stand-in for web/dist: the gate swaps between these three files."""
    root = tmp_path / "dist"
    root.mkdir()
    (root / "index.html").write_text("<html>APP SHELL</html>", encoding="utf-8")
    (root / "login.html").write_text("<html>SIGN IN</html>", encoding="utf-8")
    (root / "change-password.html").write_text("<html>CHANGE IT</html>",
                                               encoding="utf-8")
    (root / "icon.svg").write_text("<svg/>", encoding="utf-8")
    return root


def _reset_auth():
    """Leave the module the way the rest of the suite expects to find it."""
    auth.set_enabled(False)
    auth.set_state_dir(".")
    auth._failures.clear()


def _start(archive, bundle, **kw):
    cfg = server.ServerConfig(
        port=0,
        manifest=str(archive / "m.csv"),
        failures=str(archive / "f.csv"),
        output_dir=str(archive / "final"),
        tags_file=str(archive / "tags.csv"),
        static_dir=str(bundle),
        **kw,
    )
    httpd = server.make_server(cfg)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    return httpd, thread, f"http://127.0.0.1:{httpd.server_address[1]}"


@pytest.fixture
def live(archive, bundle, monkeypatch):
    """A password-protected server, set up exactly the way ``serve`` does it."""
    for name in ("STARGATE_AUTH", "STARGATE_AUTH_PASSWORD",
                 "STARGATE_ADMIN_USERNAME", "STARGATE_AUTH_DIR"):
        monkeypatch.delenv(name, raising=False)
    auth.set_state_dir(str(archive))
    auth.set_enabled(True)
    auth.ensure_seeded()
    httpd, thread, base = _start(archive, bundle)
    try:
        yield base
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)
        _reset_auth()


def _open(url, *, cookie="", method="GET", body=None, headers=None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    request = urllib.request.Request(url, data=data, method=method)
    request.add_header("Accept", "application/json")
    if data is not None:
        request.add_header("Content-Type", "application/json")
    if cookie:
        request.add_header("Cookie", cookie)
    for key, value in (headers or {}).items():
        request.add_header(key, value)
    with urllib.request.urlopen(request, timeout=10) as response:
        return response, response.read()


def _sign_in(base, password="changeme", user="admin"):
    """Return the cookie a successful sign-in hands back."""
    response, _ = _open(f"{base}/api/login", method="POST",
                        body={"username": user, "password": password})
    return response.headers.get("Set-Cookie").split(";")[0]


# --- the gate ---------------------------------------------------------------

def test_the_api_is_closed_until_you_sign_in(live):
    with pytest.raises(urllib.error.HTTPError) as exc:
        _open(f"{live}/api/health")
    assert exc.value.code == 401


def test_the_bundle_serves_the_sign_in_page_instead_of_the_shell(live):
    # Not a 401: a browser cannot put a header on the <script> tags, so an
    # unauthenticated GET has to be answered with the form itself.
    response, body = _open(f"{live}/")
    assert response.status == 200
    assert b"SIGN IN" in body and b"APP SHELL" not in body


def test_a_client_side_route_also_lands_on_sign_in(live):
    _, body = _open(f"{live}/documents")
    assert b"SIGN IN" in body


def test_branding_is_served_without_a_session(live):
    # The sign-in page and the home-screen shortcut both need these, and they
    # give nothing away.
    response, body = _open(f"{live}/icon.svg")
    assert response.status == 200 and body == b"<svg/>"


# --- signing in -------------------------------------------------------------

def test_signing_in_opens_the_api(live):
    cookie = _sign_in(live)
    response, _ = _open(f"{live}/api/health", cookie=cookie)
    assert response.status == 200


def test_the_seeded_password_forces_a_change(live):
    cookie = _sign_in(live)
    _, body = _open(f"{live}/api/login", method="POST",
                    body={"username": "admin", "password": "changeme"})
    assert json.loads(body)["must_change"] is True
    # ...and the bundle says so rather than opening the app.
    _, page = _open(f"{live}/", cookie=cookie)
    assert b"CHANGE IT" in page


def test_a_wrong_password_is_refused_without_saying_which_half(live):
    with pytest.raises(urllib.error.HTTPError) as exc:
        _open(f"{live}/api/login", method="POST",
              body={"username": "admin", "password": "nope"})
    assert exc.value.code == 401
    message = json.loads(exc.value.read())["error"]
    assert message == "Wrong username or password."

    with pytest.raises(urllib.error.HTTPError) as exc:
        _open(f"{live}/api/login", method="POST",
              body={"username": "someone-else", "password": "changeme"})
    assert json.loads(exc.value.read())["error"] == message


def test_repeated_failures_are_throttled(live):
    for _ in range(auth.MAX_FAILURES):
        with pytest.raises(urllib.error.HTTPError):
            _open(f"{live}/api/login", method="POST",
                  body={"username": "admin", "password": "nope"})
    # Even the right password now waits, so the throttle cannot be used to
    # confirm a guess.
    with pytest.raises(urllib.error.HTTPError) as exc:
        _open(f"{live}/api/login", method="POST",
              body={"username": "admin", "password": "changeme"})
    assert exc.value.code == 429


# --- changing the password --------------------------------------------------

def test_changing_the_password_clears_the_forced_change(live):
    cookie = _sign_in(live)
    response, _ = _open(f"{live}/api/password", cookie=cookie, method="POST",
                        body={"current": "changeme", "new": "a-longer-secret"})
    assert response.status == 200
    # The change bumps the token version, so the reply must carry a new cookie
    # or the page that just changed it would be signed out.
    fresh = response.headers.get("Set-Cookie").split(";")[0]
    _, page = _open(f"{live}/", cookie=fresh)
    assert b"APP SHELL" in page


def test_the_old_cookie_dies_with_the_old_password(live):
    stale = _sign_in(live)
    _open(f"{live}/api/password", cookie=stale, method="POST",
          body={"current": "changeme", "new": "a-longer-secret"})
    with pytest.raises(urllib.error.HTTPError) as exc:
        _open(f"{live}/api/health", cookie=stale)
    assert exc.value.code == 401


def test_a_short_password_is_refused(live):
    cookie = _sign_in(live)
    with pytest.raises(urllib.error.HTTPError) as exc:
        _open(f"{live}/api/password", cookie=cookie, method="POST",
              body={"current": "changeme", "new": "short"})
    assert exc.value.code == 400


def test_the_default_password_is_refused_as_the_new_one(live):
    cookie = _sign_in(live)
    with pytest.raises(urllib.error.HTTPError) as exc:
        _open(f"{live}/api/password", cookie=cookie, method="POST",
              body={"current": "changeme", "new": "changeme"})
    assert "default password" in json.loads(exc.value.read())["error"]


def test_the_wrong_current_password_is_refused(live):
    cookie = _sign_in(live)
    with pytest.raises(urllib.error.HTTPError) as exc:
        _open(f"{live}/api/password", cookie=cookie, method="POST",
              body={"current": "not-it", "new": "a-longer-secret"})
    assert exc.value.code == 401


# --- signing out ------------------------------------------------------------

def test_signing_out_invalidates_the_cookie(live):
    cookie = _sign_in(live)
    response, _ = _open(f"{live}/api/logout", cookie=cookie, method="POST")
    assert "Max-Age=0" in response.headers.get("Set-Cookie")
    _, page = _open(f"{live}/", cookie="stargate_session=")
    assert b"SIGN IN" in page


# --- what the login did not break -------------------------------------------

def test_a_script_can_still_use_its_token(archive, bundle, monkeypatch):
    """The token was always how automation authenticated; it still is."""
    monkeypatch.delenv("STARGATE_AUTH", raising=False)
    auth.set_state_dir(str(archive))
    auth.set_enabled(True)
    auth.ensure_seeded()
    httpd, thread, base = _start(archive, bundle, token="s3cret")
    try:
        response, _ = _open(f"{base}/api/health",
                            headers={"Authorization": "Bearer s3cret"})
        assert response.status == 200
        with pytest.raises(urllib.error.HTTPError):
            _open(f"{base}/api/health")
        # ...and it gets the app shell, not the sign-in page.
        _, page = _open(f"{base}/", headers={"Authorization": "Bearer s3cret"})
        assert b"APP SHELL" in page
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)
        _reset_auth()


def test_a_loopback_run_has_no_login_at_all(monkeypatch):
    """The bind is already the boundary there; a password would be friction."""
    monkeypatch.delenv("STARGATE_AUTH", raising=False)
    auth.set_enabled(server.ServerConfig(host="127.0.0.1").exposed())
    assert auth.enabled() is False


def test_a_lan_bind_turns_the_login_on(monkeypatch):
    monkeypatch.delenv("STARGATE_AUTH", raising=False)
    auth.set_enabled(server.ServerConfig(host="0.0.0.0").exposed())
    assert auth.enabled() is True
    _reset_auth()


def test_the_environment_can_force_the_login_on_or_off(monkeypatch):
    monkeypatch.setenv("STARGATE_AUTH", "0")
    auth.set_enabled(True)      # exposed, but told not to
    assert auth.enabled() is False
    monkeypatch.setenv("STARGATE_AUTH", "1")
    auth.set_enabled(False)     # loopback, but told to
    assert auth.enabled() is True
    monkeypatch.delenv("STARGATE_AUTH")
    _reset_auth()
