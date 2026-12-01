import httpx
import pytest

from clubs_discount_tracking.auth import behatsdaa_login as bl


def _login(handler):
    login = bl.BehatsdaaOtpLogin(" 123456782 ")
    login.client = httpx.Client(transport=httpx.MockTransport(handler), headers=bl.HEADERS)
    return login


def test_send_then_verify_builds_storage_state():
    seen = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append((req.method, req.url.path, dict(req.url.params), req.headers.get("organizationid")))
        if req.url.path == "/":
            return httpx.Response(200, text="<html>", headers={"set-cookie": "visid_incap_1=a; Path=/"})
        if req.url.path.endswith("loginBySms"):
            return httpx.Response(200, json={"status": True, "data": {"phone": "05*****12"}})
        return httpx.Response(
            200, json={"status": True, "data": {}}, headers={"set-cookie": "AccessToken=jwt; Path=/; HttpOnly; Secure"}
        )

    login = _login(handler)
    assert "05*****12" in login.send_code()
    state = login.verify_code(" 4821 ")
    assert seen[1] == ("POST", "/api/users/loginBySms", {"memberId": "123456782"}, "20")
    assert seen[2][2] == {"code": "4821", "memberId": "123456782"}
    token = next(c for c in state["cookies"] if c["name"] == "AccessToken")
    assert token["httpOnly"] and token["value"] == "jwt"
    ls = {e["name"]: e["value"] for e in state["origins"][0]["localStorage"]}
    assert ls == {"userToken": "true", "session_data": "0"}


def test_site_error_surfaces_its_message():
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/":
            return httpx.Response(200, text="ok")
        return httpx.Response(200, json={"status": False, "errorDescription": "שגיאה כללית", "errorId": 1})

    with pytest.raises(bl.LoginError, match="שגיאה כללית"):
        _login(handler).send_code()


def test_wrong_code_and_missing_token():
    def bad(req: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json={"status": False, "errorDescription": "קוד שגוי"})

    with pytest.raises(bl.LoginError, match="קוד שגוי"):
        _login(bad).verify_code("0000")

    def no_cookie(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"status": True})

    with pytest.raises(bl.LoginError, match="AccessToken"):
        _login(no_cookie).verify_code("1111")


def test_two_step_flow_persists_pending_session(tmp_path, monkeypatch):
    from clubs_discount_tracking.auth.vault import AuthVault

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/":
            return httpx.Response(200, text="ok", headers={"set-cookie": "incap_ses_1=s; Domain=.behatsdaa.org.il; Path=/"})
        if req.url.path.endswith("loginBySms"):
            return httpx.Response(200, json={"status": True, "data": "05*****12"})
        assert req.url.params["code"] == "4821" and "incap_ses_1=s" in req.headers.get("cookie", "")
        return httpx.Response(200, json={"status": True}, headers={"set-cookie": "AccessToken=jwt; Path=/; HttpOnly"})

    real = httpx.Client
    monkeypatch.setattr(bl.httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    vault = AuthVault(tmp_path / "v.enc", tmp_path / "k", env_key=None)
    vault.init()
    with pytest.raises(bl.LoginError, match="request a code first"):
        bl.submit_login_code(vault, "4821")
    assert bl.request_login_code(vault, "123456782") == "05*****12"
    assert bl.submit_login_code(vault, "4821") >= 2
    club = vault.get_club("behatsdaa")
    assert club["credentials"]["id_number"] == "123456782" and club["credentials"]["pending_login"] is None
    assert any(c["name"] == "AccessToken" for c in club["storage_state"]["cookies"])
