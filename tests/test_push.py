import asyncio
import json
import uuid

import httpx
import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from app.services import push_service as ps

KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
PEM = KEY.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                        serialization.NoEncryption()).decode()
SA = {"project_id": "zl-test", "client_email": "push@zl-test.iam.gserviceaccount.com", "private_key": PEM,
      "token_uri": "https://oauth2.googleapis.com/token"}


def test_assertion_is_a_valid_rs256_service_account_jwt():
    claims = jwt.decode(ps.build_assertion(SA, now=1_000_000), KEY.public_key(), algorithms=["RS256"],
                        audience=SA["token_uri"], options={"verify_exp": False})
    assert claims["iss"] == SA["client_email"] and claims["scope"] == ps.FCM_SCOPE
    assert claims["exp"] - claims["iat"] == 3600


def test_classify_fcm_responses():
    def err(code, status="INVALID_ARGUMENT"):
        return {"error": {"status": status, "details": [{"@type": "type.googleapis.com/google.firebase.fcm.v1.FcmError",
                                                         "errorCode": code}]}}
    assert ps.classify(200, {"name": "projects/x/messages/1"}) == "sent"
    assert ps.classify(404, err("UNREGISTERED", "NOT_FOUND")) == "invalid_token"
    assert ps.classify(400, err("INVALID_ARGUMENT")) == "invalid_token"
    assert ps.classify(503, err("UNAVAILABLE", "UNAVAILABLE")) == "error"   # transient: keep the token
    assert ps.classify(401, {}) == "error"                                  # our credentials, not the token


class FakeDB:
    def __init__(self, rows):
        self.info, self.rows, self.updates, self.commits = {}, rows, [], 0

    async def execute(self, stmt):
        if stmt.is_select:
            return self.rows
        self.updates.append(stmt)

    async def commit(self):
        self.commits += 1


def fake_firebase(monkeypatch, fcm_status):
    seen = []

    def handler(req: httpx.Request):
        seen.append(req)
        if req.url.host == "oauth2.googleapis.com":
            return httpx.Response(200, json={"access_token": "ya29.test", "expires_in": 3600})
        body = {} if fcm_status == 200 else {"error": {"details": [{"errorCode": "UNREGISTERED"}]}}
        return httpx.Response(fcm_status, json=body)

    real = httpx.AsyncClient
    monkeypatch.setattr(ps.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    monkeypatch.setattr(ps, "_service_account", lambda: SA)
    ps._token_cache.clear()
    return seen


def test_flush_is_a_noop_without_credentials(monkeypatch):
    monkeypatch.setattr(ps, "_service_account", lambda: None)
    db = FakeDB(rows=[])
    db.info["pending_push"] = [(uuid.uuid4(), "t", "b", {})]
    asyncio.run(ps.flush(db))
    assert "pending_push" not in db.info and db.updates == [] and db.commits == 0


def test_flush_sends_to_the_users_token(monkeypatch):
    seen = fake_firebase(monkeypatch, 200)
    uid = uuid.uuid4()
    db = FakeDB(rows=[(uid, "device-token-1")])
    db.info["pending_push"] = [(uid, "Deal confirmed", "Rs. 2900", {"deal_id": "d1", "type": "deal_confirmed"})]
    asyncio.run(ps.flush(db))
    fcm = [r for r in seen if r.url.host == "fcm.googleapis.com"]
    assert len(fcm) == 1 and fcm[0].url.path == "/v1/projects/zl-test/messages:send"
    assert fcm[0].headers["authorization"] == "Bearer ya29.test"
    msg = json.loads(fcm[0].content)["message"]
    assert msg["token"] == "device-token-1" and msg["notification"]["title"] == "Deal confirmed"
    assert msg["data"] == {"deal_id": "d1", "type": "deal_confirmed"}
    assert db.updates == []  # token is fine, nothing cleared


def test_flush_clears_a_dead_token(monkeypatch):
    fake_firebase(monkeypatch, 404)
    uid = uuid.uuid4()
    db = FakeDB(rows=[(uid, "stale-token")])
    db.info["pending_push"] = [(uid, "t", "b", {})]
    asyncio.run(ps.flush(db))
    assert len(db.updates) == 1 and db.commits == 1


def test_flush_never_raises_when_firebase_is_down(monkeypatch):
    monkeypatch.setattr(ps, "_service_account", lambda: SA)
    real = httpx.AsyncClient

    def boom(req):
        raise httpx.ConnectError("down")
    monkeypatch.setattr(ps.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(boom), **kw))
    ps._token_cache.clear()
    uid = uuid.uuid4()
    db = FakeDB(rows=[(uid, "tok")])
    db.info["pending_push"] = [(uid, "t", "b", {})]
    asyncio.run(ps.flush(db))  # must not raise: the event it describes already committed
