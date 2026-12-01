import httpx
import pytest

from clubs_discount_tracking.auth import htzone_login as hl
from clubs_discount_tracking.auth.vault import AuthVault


_REAL_CLIENT = httpx.Client


def _mock(monkeypatch, handler):
    monkeypatch.setattr(hl.httpx, "Client", lambda **kw: _REAL_CLIENT(transport=httpx.MockTransport(handler), **kw))


def _ok(req: httpx.Request) -> httpx.Response:
    assert req.url.path == "/api/auth/login"
    assert req.read() == b'{"email":"me@x.com","password":"pw"}'
    return httpx.Response(
        200,
        json={"data": {"id": 7}},
        headers=[("set-cookie", "htz_session=abc; Path=/; HttpOnly; Secure"), ("set-cookie", "htz_session_exp=1900000000; Path=/")],
    )


def test_login_returns_storage_state(monkeypatch):
    _mock(monkeypatch, _ok)
    with hl.HTZoneLogin("me@x.com", "pw") as login:
        state = login.login()
    names = {c["name"]: c for c in state["cookies"]}
    assert names["htz_session"]["httpOnly"] is True and names["htz_session_exp"]["value"] == "1900000000"


@pytest.mark.parametrize(
    "code,text",
    [("invalid_credentials", "wrong email or password"), ("too_many_requests", "too many attempts"), ("account_inactive", "not active")],
)
def test_error_codes_become_readable_messages(monkeypatch, code, text):
    _mock(monkeypatch, lambda req: httpx.Response(401, json={"error": {"code": code, "message": "x"}}))
    with pytest.raises(hl.LoginError, match=text):
        hl.HTZoneLogin("me@x.com", "bad").login()


def test_login_and_store_saves_credentials_and_session(tmp_path, monkeypatch):
    _mock(monkeypatch, _ok)
    vault = AuthVault(tmp_path / "v.enc", tmp_path / "k", env_key=None)
    vault.init()
    assert hl.login_and_store(vault, "me@x.com", "pw") >= 2
    club = vault.get_club("htzone")
    assert club["credentials"]["username"] == "me@x.com" and club["credentials"]["password"] == "pw"
    # a later call with no arguments reuses what is saved
    assert hl.login_and_store(vault) >= 2
    empty = AuthVault(tmp_path / "v2.enc", tmp_path / "k2", env_key=None)
    empty.init()
    with pytest.raises(hl.LoginError, match="required"):
        hl.login_and_store(empty)


def test_connector_refresh_session_falls_back_when_signin_fails(tmp_path, monkeypatch):
    from clubs_discount_tracking.connectors.auth_clubs import HTZoneAuthConnector

    vault = AuthVault(tmp_path / "v.enc", tmp_path / "k", env_key=None)
    vault.init()
    conn = HTZoneAuthConnector(vault)
    assert conn.refresh_session({}) is None  # no saved credentials
    _mock(monkeypatch, lambda req: httpx.Response(401, json={"error": {"code": "invalid_credentials"}}))
    assert conn.refresh_session({"username": "me@x.com", "password": "bad"}) is None
    _mock(monkeypatch, _ok)
    state = conn.refresh_session({"username": "me@x.com", "password": "pw"})
    assert state and vault.get_club("htzone")["storage_state"] == state


def test_vault_round_trips_lone_surrogates(tmp_path):
    vault = AuthVault(tmp_path / "v.enc", tmp_path / "k", env_key=None)
    vault.init()
    state = {"cookies": [], "origins": [{"origin": "https://x", "localStorage": [{"name": "a", "value": "bad \ud8c1 text עברית"}]}]}
    vault.set_storage_state("htzone", state)
    assert vault.get_club("htzone")["storage_state"] == state
