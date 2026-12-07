"""Forgotten passwords: email link for students, owner-issued link for admins, recovery codes for owners.
Emails are captured instead of sent."""
import re

import pytest
from fastapi.testclient import TestClient

from app import main
from app.api import recovery
from app.core import db, mailer

OWNER = ("owner@test.pk", "owner-password-123")


@pytest.fixture
def outbox(monkeypatch):
    sent = []
    monkeypatch.setattr(mailer, "send", lambda to, subject, body: sent.append({"to": to, "subject": subject, "body": body}))
    recovery.per_email.reset()
    return sent


def login(client, email, password="password123"):
    return client.post("/api/auth/login", json={"email": email, "password": password})


def student(client, email, password="password123"):
    if client.post("/api/auth/register", json={"email": email, "password": password}).status_code == 409:
        login(client, email, password)
    client.post("/api/auth/logout")
    return db.get_user_by_email(email)[0]


def token_from(mail):
    m = re.search(r"#reset=([A-Za-z0-9_-]+)", mail["body"])
    assert m, mail["body"]
    return m.group(1)


def forgot(client, email):
    return client.post("/api/auth/forgot", json={"email": email})


# ---- students: email link ---------------------------------------------------------------------------------
def test_student_resets_password_with_the_email_link(client, outbox):
    student(client, "forgetful@test.pk")
    other_device = TestClient(main.app)
    login(other_device, "forgetful@test.pk")
    assert forgot(client, "forgetful@test.pk").status_code == 200
    assert len(outbox) == 1 and outbox[0]["to"] == "forgetful@test.pk"
    assert outbox[0]["body"].count("http://localhost:8000/#reset=") == 1       # built from PUBLIC_URL, token after '#'
    r = client.post("/api/auth/reset", json={"token": token_from(outbox[0]), "new_password": "brand-new-pass"})
    assert r.status_code == 200
    assert login(client, "forgetful@test.pk").status_code == 401                # old password gone
    assert login(client, "forgetful@test.pk", "brand-new-pass").status_code == 200
    assert other_device.get("/api/auth/me").json()["user"] is None              # signed out everywhere


def test_reply_is_the_same_whether_or_not_the_account_exists(client, outbox):
    student(client, "real@test.pk")
    a, b = forgot(client, "real@test.pk"), forgot(client, "nobody@test.pk")
    assert a.status_code == b.status_code == 200 and a.json() == b.json()
    assert [m["to"] for m in outbox] == ["real@test.pk"]


def test_reset_link_works_only_once(client, outbox):
    student(client, "once@test.pk")
    forgot(client, "once@test.pk")
    token = token_from(outbox[0])
    assert client.post("/api/auth/reset", json={"token": token, "new_password": "first-new-pass"}).status_code == 200
    assert client.post("/api/auth/reset", json={"token": token, "new_password": "second-new-pass"}).status_code == 400


def test_expired_link_is_refused(client, outbox, monkeypatch):
    student(client, "late@test.pk")
    forgot(client, "late@test.pk")
    token = token_from(outbox[0])
    import time
    real = time.time
    monkeypatch.setattr(time, "time", lambda: real() + 31 * 60)               # 31 minutes later
    assert client.post("/api/auth/reset", json={"token": token, "new_password": "too-late-pass"}).status_code == 400


def test_a_new_request_cancels_the_older_link(client, outbox):
    student(client, "twice@test.pk")
    forgot(client, "twice@test.pk")
    first = token_from(outbox[0])
    recovery.per_email.reset()
    forgot(client, "twice@test.pk")
    assert client.post("/api/auth/reset", json={"token": first, "new_password": "new-pass-123"}).status_code == 400
    assert client.post("/api/auth/reset", json={"token": token_from(outbox[1]), "new_password": "new-pass-123"}).status_code == 200


def test_a_short_password_does_not_burn_the_link(client, outbox):
    student(client, "short@test.pk")
    forgot(client, "short@test.pk")
    token = token_from(outbox[0])
    assert client.post("/api/auth/reset", json={"token": token, "new_password": "short"}).status_code == 400
    assert client.post("/api/auth/reset", json={"token": token, "new_password": "long-enough-1"}).status_code == 200


def test_reset_emails_cannot_be_used_to_flood_an_inbox(client, outbox):
    student(client, "flood-victim@test.pk")
    for _ in range(5):
        assert forgot(client, "flood-victim@test.pk").status_code == 200
    assert len(outbox) == 1


def test_made_up_tokens_are_refused(client):
    assert client.post("/api/auth/reset", json={"token": "x" * 43, "new_password": "whatever-123"}).status_code == 400


def test_disabled_accounts_get_no_link(client, outbox):
    uid = student(client, "banned@test.pk")
    db.set_disabled(uid, True)
    forgot(client, "banned@test.pk")
    assert outbox == []


# ---- admins and owners never by email ---------------------------------------------------------------------
def make_admin(client, email):
    uid = student(client, email)
    db.set_verified(uid)                          # only verified emails can become admins
    login(client, *OWNER)
    client.post(f"/api/admin/users/{uid}/role", json={"role": "admin"})
    return uid


def test_staff_get_a_notice_but_no_link_by_email(client, outbox):
    make_admin(client, "staff@test.pk")
    forgot(client, "staff@test.pk")
    forgot(client, OWNER[0])
    assert len(outbox) == 2 and all("#reset=" not in m["body"] for m in outbox)


def test_email_link_stops_working_if_the_student_becomes_an_admin(client, outbox):
    student(client, "rising@test.pk")
    forgot(client, "rising@test.pk")
    token = token_from(outbox[0])
    make_admin(client, "rising@test.pk")
    assert client.post("/api/auth/reset", json={"token": token, "new_password": "takeover-pass-1"}).status_code == 400


def test_owner_gives_an_admin_a_one_time_link(client):
    uid = make_admin(client, "lostadmin@test.pk")
    r = client.post(f"/api/admin/users/{uid}/reset-link")
    assert r.status_code == 200 and "#reset=" in r.json()["link"]
    token = r.json()["link"].split("#reset=")[1]
    client.post("/api/auth/logout")
    weak = client.post("/api/auth/reset", json={"token": token, "new_password": "only8chr"})
    assert weak.status_code == 400                                              # staff need 12 characters
    assert client.post("/api/auth/reset", json={"token": token, "new_password": "admin-new-pass-1"}).status_code == 200
    assert login(client, "lostadmin@test.pk", "admin-new-pass-1").status_code == 200
    login(client, *OWNER)
    actions = [e["action"] for e in client.get("/api/admin/audit").json()["items"]]
    assert "admin_reset_link" in actions and "admin_password_reset" in actions


def test_only_owners_make_admin_reset_links_and_only_for_admins(client):
    target = make_admin(client, "target@test.pk")
    stud = student(client, "stud@test.pk")
    login(client, *OWNER)
    assert client.post(f"/api/admin/users/{stud}/reset-link").status_code == 400      # students use email
    owner_id = db.get_user_by_email(OWNER[0])[0]
    assert client.post(f"/api/admin/users/{owner_id}/reset-link").status_code == 400  # not yourself
    make_admin(client, "other-admin@test.pk")
    login(client, "other-admin@test.pk")
    assert client.post(f"/api/admin/users/{target}/reset-link").status_code == 403    # admins cannot


# ---- owners: recovery codes -------------------------------------------------------------------------------
def codes_for_owner(client):
    login(client, *OWNER)
    r = client.post("/api/admin/recovery-codes", json={"password": OWNER[1]})
    assert r.status_code == 200
    return r.json()["codes"]


def test_creating_codes_needs_the_password_again(client):
    login(client, *OWNER)
    assert client.post("/api/admin/recovery-codes", json={"password": "wrong-password"}).status_code == 401


def test_admins_cannot_have_recovery_codes(client):
    make_admin(client, "codeless@test.pk")
    login(client, "codeless@test.pk")
    assert client.post("/api/admin/recovery-codes", json={"password": "password123"}).status_code == 403


def test_owner_recovers_with_a_code_once(client):
    codes = codes_for_owner(client)
    assert len(codes) == 8 and len(set(codes)) == 8 and re.fullmatch(r"([A-Z2-9]{4}-){3}[A-Z2-9]{4}", codes[0])
    assert client.get("/api/admin/recovery-codes").json()["remaining"] == 8
    other = TestClient(main.app)
    login(other, *OWNER)
    client.post("/api/auth/logout")
    new = "owner-recovered-1"
    code = codes[0].lower().replace("-", " ")                               # typed loosely: still accepted
    r = client.post("/api/auth/recover", json={"email": OWNER[0], "code": code, "new_password": new})
    assert r.status_code == 200 and r.json()["codes_left"] == 7
    assert other.get("/api/auth/me").json()["user"] is None                  # old sessions ended
    again = client.post("/api/auth/recover", json={"email": OWNER[0], "code": codes[0], "new_password": new})
    assert again.status_code == 401                                          # each code works once
    assert login(client, OWNER[0], new).status_code == 200
    # put the shared test owner's password back for the other tests
    client.post("/api/auth/password", json={"current_password": new, "new_password": OWNER[1]})


def test_new_codes_cancel_the_old_ones(client):
    old = codes_for_owner(client)
    codes_for_owner(client)
    r = client.post("/api/auth/recover", json={"email": OWNER[0], "code": old[1], "new_password": "whatever-long-1"})
    assert r.status_code == 401


def test_codes_only_work_for_owners_and_with_the_right_email(client):
    codes = codes_for_owner(client)
    student(client, "imposter@test.pk")
    r = client.post("/api/auth/recover", json={"email": "imposter@test.pk", "code": codes[2], "new_password": "imposter-pass-1"})
    assert r.status_code == 401
    assert client.post("/api/auth/recover", json={"email": OWNER[0], "code": "AAAA-BBBB-CCCC-DDDD",
                                                  "new_password": "guess-pass-123"}).status_code == 401


def test_short_new_password_does_not_waste_a_code(client):
    codes = codes_for_owner(client)
    assert client.post("/api/auth/recover", json={"email": OWNER[0], "code": codes[3], "new_password": "short"}).status_code == 400
    assert client.get("/api/admin/recovery-codes").json()["remaining"] == 8


def test_recovery_attempts_are_rate_limited(client):
    codes = [client.post("/api/auth/recover", json={"email": OWNER[0], "code": "AAAA-BBBB-CCCC-DDDD",
                                                    "new_password": "guess-pass-123"}).status_code for _ in range(11)]
    assert codes[-1] == 429


def test_codes_are_stored_hashed(client):
    codes = codes_for_owner(client)
    import sqlite3
    from app.core.config import DB_PATH
    stored = [r[0] for r in sqlite3.connect(DB_PATH).execute("SELECT code_hash FROM recovery_codes")]
    assert all(c.replace("-", "") not in " ".join(stored) for c in codes) and all(len(h) == 64 for h in stored)


# ---- where the link can go ---------------------------------------------------------------------------------
def test_the_reply_never_contains_the_link(client, outbox):
    student(client, "privacy@test.pk")
    r = forgot(client, "privacy@test.pk")
    token = token_from(outbox[0])
    assert token not in r.text and "#reset=" not in r.text        # the link goes only to the account's inbox


def test_links_are_never_logged_on_a_real_deployment(monkeypatch, caplog):
    monkeypatch.setattr(mailer, "PUBLIC_URL", "https://helpdesk.example.edu")
    mailer.send("someone@test.pk", "Reset", "Open https://helpdesk.example.edu/#reset=SECRET-TOKEN")
    assert "SECRET-TOKEN" not in caplog.text and "NOT sent" in caplog.text


def test_links_are_shown_in_the_log_only_on_localhost(monkeypatch, caplog):
    monkeypatch.setattr(mailer, "PUBLIC_URL", "http://localhost:8000")
    mailer.send("someone@test.pk", "Reset", "Open http://localhost:8000/#reset=DEV-TOKEN")
    assert "DEV-TOKEN" in caplog.text
