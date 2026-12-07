"""Attacks found in the security review, each tested so it cannot come back:
votes on other people's answers, faked IP addresses, password guessing from many addresses, pre-registering an
owner's email, making an impostor an admin, stretching a reset link, huge request bodies, memory filling."""
import logging
import re
import time

import pytest
from fastapi.testclient import TestClient

from app import main
from app.api import auth, recovery
from app.core import db, mailer, security

OWNER = ("owner@test.pk", "owner-password-123")


def ask(client, q="What is the application fee?"):
    return client.post("/api/chat", json={"message": q})


def register(client, email, password="password123"):
    r = client.post("/api/auth/register", json={"email": email, "password": password})
    if r.status_code == 409:
        client.post("/api/auth/login", json={"email": email, "password": password})
    return db.get_user_by_email(email)[0]


# ---- votes ------------------------------------------------------------------------------------------------
def test_nobody_can_vote_on_someone_elses_answer(client, fake_llm):
    d = ask(client).json()
    stranger = TestClient(main.app)
    for vote in ({"chat_id": d["chat_id"], "value": -1},                                 # no token
                 {"chat_id": d["chat_id"], "value": -1, "vote_token": "guessed-token"}):  # wrong token
        assert stranger.post("/api/feedback", json=vote).status_code == 404
    assert client.post("/api/feedback", json={"chat_id": d["chat_id"], "value": 1,
                                              "vote_token": d["vote_token"]}).status_code == 200


def test_signed_in_users_can_vote_on_their_saved_chats_only(client, fake_llm):
    register(client, "voter@test.pk")
    chat_id = ask(client).json()["chat_id"]
    assert client.post("/api/feedback", json={"chat_id": chat_id, "value": 1}).status_code == 200
    other = TestClient(main.app)
    register(other, "other-voter@test.pk")
    assert other.post("/api/feedback", json={"chat_id": chat_id, "value": -1}).status_code == 404


def test_vote_tokens_are_stored_hashed(client, fake_llm):
    d = ask(client).json()
    import sqlite3
    from app.core.config import DB_PATH
    stored = sqlite3.connect(DB_PATH).execute("SELECT vote_hash FROM chat_log WHERE id=?", (d["chat_id"],)).fetchone()[0]
    assert stored != d["vote_token"] and len(stored) == 64


# ---- faked IP addresses -----------------------------------------------------------------------------------
def test_a_fake_forwarded_for_header_does_not_skip_rate_limits(client, monkeypatch):
    monkeypatch.setattr(auth.auth_limiter, "limit", 3)
    codes = [client.post("/api/auth/login", json={"email": f"x{i}@test.pk", "password": "p"},
                         headers={"X-Forwarded-For": f"10.0.0.{i}"}).status_code for i in range(4)]
    assert codes[-1] == 429                       # direct mode: the header is ignored


def test_behind_a_proxy_only_the_proxys_entry_counts(monkeypatch):
    monkeypatch.setattr(security, "TRUSTED_PROXY_HOPS", 1)

    class Req:                                    # visitor wrote "1.2.3.4", our proxy appended the real 9.9.9.9
        client = type("C", (), {"host": "10.0.0.1"})()
        headers = {"x-forwarded-for": "1.2.3.4, 9.9.9.9"}
    assert security.client_ip(Req()) == "9.9.9.9"
    Req.headers = {}
    assert security.client_ip(Req()) == "10.0.0.1"


def test_start_commands_do_not_trust_any_forwarded_header():
    from app.core.config import ROOT
    for f in ("render.yaml", "Procfile", "Dockerfile"):
        assert "forwarded-allow-ips" not in (ROOT / f).read_text(encoding="utf-8"), f


# ---- password guessing ------------------------------------------------------------------------------------
def test_one_account_is_protected_even_from_many_addresses(client, monkeypatch):
    monkeypatch.setattr(auth.auth_limiter, "limit", 1000)     # pretend every guess comes from a new IP
    auth.failed_logins.reset()
    register(client, "target-of-guessing@test.pk")
    client.post("/api/auth/logout")
    for i in range(10):
        assert client.post("/api/auth/login", json={"email": "target-of-guessing@test.pk",
                                                    "password": f"guess-{i}"}).status_code == 401
    right = client.post("/api/auth/login", json={"email": "target-of-guessing@test.pk", "password": "password123"})
    assert right.status_code == 429                         # paused, even with the right password
    other = client.post("/api/auth/login", json={"email": "someone-else-entirely@test.pk", "password": "x"})
    assert other.status_code == 401                         # other accounts are not affected
    auth.failed_logins.reset()


def test_recovery_codes_are_limited_per_account_too(client, monkeypatch):
    monkeypatch.setattr(auth.auth_limiter, "limit", 1000)
    auth.failed_logins.reset()
    for _ in range(10):
        client.post("/api/auth/recover", json={"email": OWNER[0], "code": "AAAA-BBBB-CCCC-DDDD",
                                               "new_password": "guess-pass-123"})
    r = client.post("/api/auth/recover", json={"email": OWNER[0], "code": "AAAA-BBBB-CCCC-DDDD",
                                               "new_password": "guess-pass-123"})
    assert r.status_code == 429
    auth.failed_logins.reset()


# ---- owner email registered by someone else ---------------------------------------------------------------
def test_pre_registering_an_owner_email_gives_no_owner_rights(client, monkeypatch, caplog):
    register(client, "future-owner@test.pk", "attacker-pass-1")      # attacker signs up first ...
    monkeypatch.setattr(auth, "OWNER_EMAILS", auth.OWNER_EMAILS | {"future-owner@test.pk"})   # ... then it is listed
    with caplog.at_level(logging.ERROR):
        auth.ensure_owner_accounts()
    assert "reset_owner_password.py future-owner@test.pk" in caplog.text
    assert client.get("/api/auth/me").json()["user"]["role"] == "user"
    assert client.get("/api/admin/me").status_code == 403
    # the real owner claims it on the server: the attacker's session is thrown out
    uid = db.get_user_by_email("future-owner@test.pk")[0]
    db.claim_owner(uid, *auth._new_hash("real-owner-pass-1"))
    assert client.get("/api/auth/me").json()["user"] is None
    assert client.post("/api/auth/login", json={"email": "future-owner@test.pk",
                                                "password": "real-owner-pass-1"}).json()["role"] == "owner"


def test_removing_an_owner_from_the_config_removes_the_rights(client, monkeypatch):
    client.post("/api/auth/login", json={"email": OWNER[0], "password": OWNER[1]})
    monkeypatch.setattr(auth, "OWNER_EMAILS", frozenset())
    assert client.get("/api/admin/me").status_code == 403


# ---- impostor admins --------------------------------------------------------------------------------------
@pytest.fixture
def outbox(monkeypatch):
    sent = []
    monkeypatch.setattr(mailer, "send", lambda to, subject, body: sent.append(body))
    recovery.per_email.reset()
    return sent


def test_only_verified_emails_can_become_admins(client, outbox):
    uid = register(client, "dean@test.pk")                     # anyone could have typed this address
    client.post("/api/auth/logout")
    client.post("/api/auth/login", json={"email": OWNER[0], "password": OWNER[1]})
    r = client.post(f"/api/admin/users/{uid}/role", json={"role": "admin"})
    assert r.status_code == 409 and "not verified" in r.json()["detail"]
    # the real dean opens the link sent to their inbox: now the address is proven
    client.post("/api/auth/forgot", json={"email": "dean@test.pk"})
    token = re.search(r"#reset=([A-Za-z0-9_-]+)", outbox[0]).group(1)
    assert client.post("/api/auth/reset", json={"token": token, "new_password": "dean-new-pass"}).status_code == 200
    client.post("/api/auth/login", json={"email": OWNER[0], "password": OWNER[1]})
    assert client.post(f"/api/admin/users/{uid}/role", json={"role": "admin"}).status_code == 200
    users = {u["email"]: u for u in client.get("/api/admin/users").json()["items"]}
    assert users["dean@test.pk"]["verified"] is True


# ---- reset links ------------------------------------------------------------------------------------------
def test_retrying_with_a_short_password_cannot_keep_a_link_alive(client, outbox, monkeypatch):
    register(client, "stretch@test.pk")
    client.post("/api/auth/forgot", json={"email": "stretch@test.pk"})
    token = re.search(r"#reset=([A-Za-z0-9_-]+)", outbox[0]).group(1)
    real = time.time
    monkeypatch.setattr(time, "time", lambda: real() + 29 * 60)         # 29 of the 30 minutes later
    assert client.post("/api/auth/reset", json={"token": token, "new_password": "short"}).status_code == 400
    monkeypatch.setattr(time, "time", lambda: real() + 31 * 60)         # the original expiry still applies
    assert client.post("/api/auth/reset", json={"token": token, "new_password": "long-enough-1"}).status_code == 400


def test_a_reset_token_cannot_be_used_twice_even_at_once():
    uid = db.get_user_by_email(OWNER[0])[0]
    db.create_reset_token("h" * 64, uid, "email", 600)
    assert db.take_reset_token("h" * 64) is not None and db.take_reset_token("h" * 64) is None


# ---- request size and memory ------------------------------------------------------------------------------
def test_huge_request_bodies_are_refused_before_reading(client):
    r = client.post("/api/chat", content=b"x" * (65 * 1024), headers={"Content-Type": "application/json"})
    assert r.status_code == 413


def test_made_up_keys_cannot_fill_the_memory(monkeypatch):
    lim = security.RateLimiter(1, 60, "")
    monkeypatch.setattr(security.RateLimiter, "MAX_KEYS", 100)
    real = time.time
    for i in range(150):
        lim.check(f"fake-{i}@x.pk")
    monkeypatch.setattr(time, "time", lambda: real() + 120)            # their window has passed
    lim.check("new@x.pk")
    assert lim.size() <= 2
    lim.blocked("unused@x.pk")
    assert lim.size() <= 2                                             # looking does not store anything


def test_security_headers(client):
    h = client.get("/").headers
    assert "base-uri 'none'" in h["content-security-policy"] and h["x-frame-options"] == "DENY"
    assert "strict-transport-security" not in h                         # only when PUBLIC_URL is https
