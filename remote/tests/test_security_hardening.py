import asyncio
import ipaddress

from fastapi.testclient import TestClient
import pytest

from app.config import settings
from app.firmware.providers import base
from app.firmware.providers.dlink import DlinkFirmwareProvider
from app.main import app
from app import mailer
from app import auth


def test_oversized_request_is_rejected_before_form_parsing():
    with TestClient(app) as client:
        response=client.post("/login",content=b"x"*(settings.max_request_bytes+1),headers={"content-type":"application/x-www-form-urlencoded"})
    assert response.status_code==413
    assert response.json()["error"]=="Тело запроса слишком велико"


def test_dynamic_responses_have_security_and_private_cache_headers():
    with TestClient(app) as client:
        response=client.get("/login")
    assert response.headers["x-content-type-options"]=="nosniff"
    assert response.headers["x-frame-options"]=="DENY"
    assert "frame-ancestors 'none'" in response.headers["content-security-policy"]
    assert response.headers["cache-control"]=="no-store"
    assert response.headers["cross-origin-opener-policy"]=="same-origin"
    assert response.headers["cross-origin-resource-policy"]=="same-origin"
    assert response.headers["x-permitted-cross-domain-policies"]=="none"

def test_unauthenticated_api_response_has_security_headers(monkeypatch):
    monkeypatch.setattr(settings, "auth_disabled", False)
    with TestClient(app) as client:
        response = client.get("/api/devices")
    assert response.status_code == 401
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-content-type-options"] == "nosniff"

@pytest.mark.parametrize(("content", "media_type", "expected"), [
    ("", "application/json", 400),
    ("[]", "application/json", 422),
    ("{}", "text/plain", 415),
])
def test_json_endpoint_returns_client_error_for_invalid_body(monkeypatch, content, media_type, expected):
    monkeypatch.setattr(settings, "auth_disabled", True)
    with TestClient(app) as client:
        response = client.post("/api/session/touch", content=content, headers={"content-type": media_type})
    assert response.status_code == expected
    assert "detail" in response.json()

def test_csrf_token_is_bound_to_its_session():
    from app.security import csrf_token, valid_csrf_token

    token = csrf_token("session-one")
    assert valid_csrf_token(token, "session-one")
    assert not valid_csrf_token(token, "session-two")
    assert not valid_csrf_token(token)

def test_database_id_bounds_and_json_name_types(monkeypatch):
    monkeypatch.setattr(settings, "auth_disabled", True)
    with TestClient(app) as client:
        assert client.head("/login").status_code == 200
        csrf = client.cookies["csrf"]
        large_id = 2**63
        assert client.get(f"/devices/{large_id}/edit").status_code == 422
        assert client.post("/api/devices/move", json={"csrf": csrf, "device_ids": [large_id]}).status_code == 422
        assert client.post("/api/folders", json={"csrf": csrf, "name": None}).status_code == 422
        assert client.post("/api/connection-profiles", json={"csrf": csrf, "name": {}}).status_code == 422

def test_login_limit_for_account_is_scoped_to_client_address(monkeypatch):
    monkeypatch.setattr(auth, "_attempts", auth.OrderedDict())
    limited = auth.rate_key("192.0.2.1", "Admin")
    for _ in range(5):
        auth.record_login_failure(limited)
    assert not auth.login_allowed(limited)
    assert auth.login_allowed(auth.rate_key("192.0.2.2", "admin"))

@pytest.mark.parametrize("password", ["Qwertyuiopasd", "aaaaaaaaaaaa1", "Password1234!", "PrefixExampleUserSuffix"])
def test_password_policy_rejects_common_patterns_and_login(password):
    with pytest.raises(ValueError):
        auth.validate_password(password, "exampleuser")


def test_hsts_is_only_enabled_for_secure_cookie_configuration(monkeypatch):
    monkeypatch.setattr(settings,"session_cookie_secure",True)
    with TestClient(app) as client:
        response=client.get("/login")
    assert response.headers["strict-transport-security"] == f"max-age={settings.hsts_max_age}"
    assert "__Host-csrf=" in response.headers["set-cookie"] and "Secure" in response.headers["set-cookie"]


def test_unknown_account_still_runs_password_verification(monkeypatch):
    calls=[]
    monkeypatch.setattr(auth,"verify_password",lambda password_hash,password:calls.append((password_hash,password)) or False)
    assert auth.verify_user_credentials(None,"guess") is False
    assert len(calls)==1 and calls[0][1]=="guess"


def test_login_attempt_cache_is_bounded(monkeypatch):
    monkeypatch.setattr(auth,"_max_attempt_keys",3)
    auth._attempts.clear()
    for index in range(5):
        auth.record_login_failure(f"client:{index}")
    assert len(auth._attempts)==3
    auth._attempts.clear()


def test_smtp_rejects_loopback_before_connection(monkeypatch):
    monkeypatch.setattr(mailer.socket,"getaddrinfo",lambda *args,**kwargs:[(2,1,6,"",("127.0.0.1",25))])
    connected=[]
    monkeypatch.setattr(mailer.smtplib,"SMTP",lambda *args,**kwargs:connected.append(args))
    with pytest.raises(mailer.MailDeliveryError,match="запрещённый служебный адрес"):
        mailer._send_email({"host":"mail.internal","port":25,"encryption":"none","username":"","sender_email":"from@example.com","sender_name":"Monitor","recipients":["to@example.com"]},"","Test","Body")
    assert connected==[]


def test_redirect_target_is_validated_before_second_request(monkeypatch):
    class Response:
        status_code=302
        headers={"location":"http://127.0.0.1/internal"}
        encoding="utf-8"
        async def __aenter__(self):return self
        async def __aexit__(self,*args):return None
    class Client:
        calls=0
        def __init__(self,*args,**kwargs):pass
        async def __aenter__(self):return self
        async def __aexit__(self,*args):return None
        def stream(self,*args,**kwargs):self.calls+=1;return Response()
    client=Client()
    monkeypatch.setattr(base.httpx,"AsyncClient",lambda *args,**kwargs:client)
    def validate(url):
        host=url.split("/",3)[2].split(":",1)[0]
        try:
            if not ipaddress.ip_address(host).is_global:raise ValueError("private target")
        except ValueError as exc:
            if str(exc)=="private target":raise
    with pytest.raises(ValueError,match="private target"):
        asyncio.run(base.fetch_limited("https://vendor.example/firmware",validate))
    assert client.calls==1


def test_dlink_redirect_handler_rejects_target_before_following():
    handler=DlinkFirmwareProvider._SafeRedirectHandler(DlinkFirmwareProvider().validate_source)
    with pytest.raises(ValueError):
        handler.redirect_request(None,None,302,"Found",{},"http://127.0.0.1/internal")
