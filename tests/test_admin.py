"""Roles and the admin dashboard: who may see and change what. These are the security rules of the app,
so every forbidden action is tested, not only the allowed ones."""
import pytest
from fastapi.testclient import TestClient

from app import main
from app.core import db

OWNER = ("owner@test.pk", "owner-password-123")
ADMIN_GETS = ["/api/admin/me", "/api/admin/overview", "/api/admin/unanswered", "/api/admin/disliked",
              "/api/admin/flagged", "/api/admin/users", "/api/admin/audit"]


def login(client, email, password="password123"):
    return client.post("/api/auth/login", json={"email": email, "password": password})


def student(client, email, verified=True):
    """Create a student account (signed in afterwards) and return its id. verified=True stands for "has opened
    an email link" (tested for real in test_recovery.py)."""
    r = client.post("/api/auth/register", json={"email": email, "password": "password123"})
    if r.status_code == 409:                     # already created by an earlier test: just sign in
        login(client, email)
    uid = db.get_user_by_email(email)[0]
    if verified:
        db.set_verified(uid)
    return uid


def as_owner(client):
    client.post("/api/auth/logout")
    assert login(client, *OWNER).status_code == 200


def make_admin(client, email):
    """Owner promotes a new student to admin; afterwards the client is signed in as that admin."""
    uid = student(client, email)
    as_owner(client)
    assert client.post(f"/api/admin/users/{uid}/role", json={"role": "admin"}).status_code == 200
    client.post("/api/auth/logout")
    assert login(client, email).status_code == 200
    return uid


# ---- who can open the dashboard ---------------------------------------------------------------------------
@pytest.mark.parametrize("path", ADMIN_GETS)
def test_guests_are_refused(client, path):
    client.post("/api/auth/logout")
    assert client.get(path).status_code == 401


@pytest.mark.parametrize("path", ADMIN_GETS)
def test_students_are_refused(client, path):
    student(client, "plain@test.pk")
    assert client.get(path).status_code == 403


def test_owner_account_is_created_from_the_configuration(client):
    r = login(client, *OWNER)
    assert r.status_code == 200 and r.json()["role"] == "owner"
    assert client.get("/api/auth/me").json()["user"]["role"] == "owner"
    assert client.get("/api/admin/overview").status_code == 200


def test_nobody_can_sign_up_with_an_owner_email(client):
    r = client.post("/api/auth/register", json={"email": "OWNER@test.pk", "password": "password123"})
    assert r.status_code == 409          # same reply as a taken email: does not reveal it is an owner


def test_staff_sessions_are_short(client):
    r = login(client, *OWNER)
    assert "max-age=43200" in r.headers["set-cookie"].lower()           # 12 hours
    student_resp = client.post("/api/auth/register", json={"email": "long@test.pk", "password": "password123"})
    assert "max-age=2592000" in student_resp.headers["set-cookie"].lower()   # 30 days


# ---- making and removing admins (owner only) --------------------------------------------------------------
def test_owner_can_make_an_admin_and_it_is_audited(client):
    make_admin(client, "newadmin@test.pk")
    assert client.get("/api/admin/overview").status_code == 200
    entry = client.get("/api/admin/audit").json()["items"][0]
    assert entry["actor"] == OWNER[0] and entry["action"] == "make_admin" and entry["target"] == "newadmin@test.pk"


def test_promotion_signs_the_user_out_so_new_rights_need_a_new_sign_in(client):
    uid = student(client, "resign@test.pk")
    other_device = TestClient(main.app)
    login(other_device, "resign@test.pk")
    as_owner(client)
    client.post(f"/api/admin/users/{uid}/role", json={"role": "admin"})
    assert other_device.get("/api/auth/me").json()["user"] is None


def test_admins_cannot_make_admins(client):
    target = student(client, "wannabe@test.pk")
    make_admin(client, "admin1@test.pk")
    r = client.post(f"/api/admin/users/{target}/role", json={"role": "admin"})
    assert r.status_code == 403 and db.get_user(target)[2] == "user"


def test_owner_role_cannot_be_given_through_the_website(client):
    uid = student(client, "sneaky@test.pk")
    as_owner(client)
    assert client.post(f"/api/admin/users/{uid}/role", json={"role": "owner"}).status_code == 422


def test_demoted_admin_loses_access_at_once(client):
    uid = make_admin(client, "demoted@test.pk")
    admin_device = TestClient(main.app)
    login(admin_device, "demoted@test.pk")
    as_owner(client)
    client.post(f"/api/admin/users/{uid}/role", json={"role": "user"})
    assert admin_device.get("/api/admin/overview").status_code == 401     # signed out
    login(admin_device, "demoted@test.pk")
    assert admin_device.get("/api/admin/overview").status_code == 403     # and no longer an admin


def test_nobody_can_change_an_owner(client):
    owner_id = db.get_user_by_email(OWNER[0])[0]
    make_admin(client, "admin2@test.pk")
    assert client.post(f"/api/admin/users/{owner_id}/status", json={"disabled": True}).status_code == 403


def test_nobody_can_change_their_own_account(client):
    as_owner(client)
    owner_id = db.get_user_by_email(OWNER[0])[0]
    assert client.post(f"/api/admin/users/{owner_id}/role", json={"role": "user"}).status_code == 400
    uid = make_admin(client, "selfie@test.pk")
    assert client.post(f"/api/admin/users/{uid}/status", json={"disabled": True}).status_code == 400


def test_unknown_user_is_404(client):
    as_owner(client)
    assert client.post("/api/admin/users/999999/role", json={"role": "admin"}).status_code == 404


# ---- disabling accounts -----------------------------------------------------------------------------------
def test_admin_can_disable_and_enable_a_student(client):
    uid = student(client, "troll@test.pk")
    troll_device = TestClient(main.app)
    login(troll_device, "troll@test.pk")
    make_admin(client, "mod@test.pk")
    assert client.post(f"/api/admin/users/{uid}/status", json={"disabled": True}).status_code == 200
    assert troll_device.get("/api/auth/me").json()["user"] is None            # signed out everywhere
    assert login(troll_device, "troll@test.pk").status_code == 403            # cannot sign in again
    assert login(troll_device, "troll@test.pk", "wrong-password").status_code == 401   # no hint without password
    client.post(f"/api/admin/users/{uid}/status", json={"disabled": False})
    assert login(troll_device, "troll@test.pk").status_code == 200
    actions = [e["action"] for e in client.get("/api/admin/audit").json()["items"]]
    assert actions[:2] == ["enable", "disable"]


def test_only_an_owner_can_disable_an_admin(client):
    victim = make_admin(client, "victim@test.pk")
    make_admin(client, "rogue@test.pk")
    assert client.post(f"/api/admin/users/{victim}/status", json={"disabled": True}).status_code == 403
    as_owner(client)
    assert client.post(f"/api/admin/users/{victim}/status", json={"disabled": True}).status_code == 200


# ---- what admins see ---------------------------------------------------------------------------------------
def test_dashboard_lists_unanswered_questions_without_revealing_who_asked(client, monkeypatch):
    from app.rag import llm, pipeline
    monkeypatch.setattr(pipeline, "LLM_READY", True)
    monkeypatch.setattr(llm, "generate", lambda q, h, p: ("I could not find that in KSBL's information.", "fake"))
    student(client, "asker@test.pk")
    client.post("/api/chat", json={"message": "What is the name of the cafeteria cook?"})
    as_owner(client)
    items = client.get("/api/admin/unanswered").json()["items"]
    assert items[0]["question"] == "What is the name of the cafeteria cook?"
    assert "asker@test.pk" not in str(items) and "email" not in items[0] and "user_id" not in items[0]


def test_overview_has_monitoring_numbers(client):
    as_owner(client)
    d = client.get("/api/admin/overview").json()
    for key in ("questions", "questions_24h", "unanswered", "thumbs_down", "flagged", "models", "users_by_role"):
        assert key in d


def test_users_list_shows_roles(client):
    student(client, "listed@test.pk")
    as_owner(client)
    roles = {u["email"]: u["role"] for u in client.get("/api/admin/users").json()["items"]}
    assert roles["listed@test.pk"] == "user" and roles[OWNER[0]] == "owner"
    assert "pw_hash" not in str(client.get("/api/admin/users").json())


# ---- general protections ----------------------------------------------------------------------------------
def test_cross_site_requests_are_refused(client):
    as_owner(client)
    uid = student(TestClient(main.app), "csrf@test.pk")
    evil = {"Origin": "https://evil.example"}
    assert client.post(f"/api/admin/users/{uid}/role", json={"role": "admin"}, headers=evil).status_code == 403
    assert client.post("/api/auth/logout", headers=evil).status_code == 403
    same = {"Origin": "http://testserver"}
    assert client.post(f"/api/admin/users/{uid}/role", json={"role": "admin"}, headers=same).status_code == 200


def test_api_responses_are_never_cached(client):
    as_owner(client)
    assert client.get("/api/admin/overview").headers["cache-control"] == "no-store"


@pytest.mark.parametrize("path", ["/admin", "/admin/admin.js", "/admin/admin.css"])
def test_dashboard_files_do_not_exist_for_guests_and_students(client, path):
    client.post("/api/auth/logout")
    guest = client.get(path)
    assert guest.status_code == 404 and guest.json() == client.get("/no-such-page").json()   # same as a missing page
    student(client, "nosy@test.pk")
    assert client.get(path).status_code == 404


@pytest.mark.parametrize("path", ["/admin/admin.html", "/admin/../app/core/config.py", "/static/admin.html",
                                  "/static/js/admin.js"])
def test_no_other_way_to_the_dashboard_files(client, path):
    as_owner(client)
    assert client.get(path).status_code == 404


def test_dashboard_is_served_to_staff_only_and_never_cached(client):
    as_owner(client)
    for path in ("/admin", "/admin/admin.js", "/admin/admin.css"):
        r = client.get(path)
        assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    assert "noindex" in client.get("/admin").headers["x-robots-tag"]


def test_main_page_has_no_admin_link_in_its_html(client):
    assert "/admin" not in client.get("/").text


# ---- changing your password -------------------------------------------------------------------------------
def test_password_change_needs_the_current_password_and_signs_out_other_devices(client):
    student(client, "pw@test.pk")
    other = TestClient(main.app)
    login(other, "pw@test.pk")
    bad = client.post("/api/auth/password", json={"current_password": "nope-nope", "new_password": "newpass123"})
    assert bad.status_code == 401
    ok = client.post("/api/auth/password", json={"current_password": "password123", "new_password": "newpass123"})
    assert ok.status_code == 200
    assert client.get("/api/auth/me").json()["user"]["email"] == "pw@test.pk"   # this device stays signed in
    assert other.get("/api/auth/me").json()["user"] is None                     # others are signed out
    assert login(other, "pw@test.pk", "newpass123").status_code == 200


def test_staff_need_longer_passwords(client):
    as_owner(client)
    r = client.post("/api/auth/password", json={"current_password": OWNER[1], "new_password": "short123"})
    assert r.status_code == 400


def test_api_docs_are_off_by_default(client):
    assert client.get("/docs").status_code == 404 and client.get("/openapi.json").status_code == 404


def test_feedback_is_rate_limited(client):
    codes = [client.post("/api/feedback", json={"chat_id": 999999, "value": 1}).status_code for _ in range(31)]
    assert codes[-1] == 429


# ---- documents ----------------------------------------------------------------------------------
NOTICE = ("Notice: the Spring 2027 hostel registration closes on 14 February 2027. "
          "Students must submit the zebrafish-form at the Student Affairs office. Late registration costs extra.").encode()


def upload(client, name="notice.txt", data=NOTICE, title="Hostel notice", category="Official Notice"):
    return client.post("/api/admin/documents", params={"title": title, "category": category, "filename": name, "valid_for": "Spring 2027"},
                       content=data, headers={"content-type": "application/octet-stream"})


def test_documents_need_admin(client):
    assert client.get("/api/admin/documents").status_code == 401
    student(client, "docstudent@test.pk")
    assert client.get("/api/admin/documents").status_code == 403
    assert upload(client).status_code == 403


def test_document_lifecycle(client, monkeypatch):
    from app.rag import pipeline
    monkeypatch.setattr(pipeline, "get_retriever", pipeline.get_retriever)      # real retriever
    as_owner(client)
    r = upload(client)
    assert r.status_code == 200, r.text
    doc = r.json()
    assert doc["n_chunks"] >= 1 and doc["status"] == "active"
    assert upload(client).status_code == 400                                     # same file twice
    assert upload(client, name="x.exe", data=b"MZ" + b"a" * 200).status_code == 400
    assert upload(client, name="t.txt", data=b"tiny", title="t").status_code == 400  # no readable text
    assert upload(client, name="n2.txt", data=NOTICE + b"2", category="Nope").status_code == 400
    # the bot can now find it, and the public link works
    from app.rag import pipeline as pl
    assert any(p["id"] >= 1_000_000 for p in pl.get_retriever().retrieve("when does hostel registration close zebrafish"))
    assert client.get(f"/documents/{doc['id']}/notice.txt").status_code == 200
    # hide: gone from search and from the public link
    assert client.post(f"/api/admin/documents/{doc['id']}/status", json={"hidden": True}).status_code == 200
    assert client.get(f"/documents/{doc['id']}/notice.txt").status_code == 404
    assert not any(p["id"] >= 1_000_000 for p in pl.get_retriever().retrieve("when does hostel registration close zebrafish"))
    assert client.post("/api/admin/reindex").status_code == 200
    assert client.delete(f"/api/admin/documents/{doc['id']}").status_code == 200
    assert client.delete(f"/api/admin/documents/{doc['id']}").status_code == 404
    actions = [a["action"] for a in client.get("/api/admin/audit").json()["items"]]
    assert {"add_document", "hide_document", "delete_document", "reindex"} <= set(actions)


def test_docx_and_pdf_text(client):
    import io, zipfile
    from app.rag import documents
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("word/document.xml", "<w:document><w:p><w:r><w:t>" + "Fee notice for BBA students &amp; MBA students. " * 4 + "</w:t></w:r></w:p></w:document>")
    assert "BBA students & MBA" in documents.extract_text(buf.getvalue(), "docx")
    with pytest.raises(documents.DocError):
        documents.extract_text(b"%PDF-1.4 junk", "pdf")
