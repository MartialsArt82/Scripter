from argparse import Namespace
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from io import BytesIO
import json
from unittest.mock import MagicMock
from uuid import uuid4
from zipfile import ZipFile

import pytest
from fastapi.testclient import TestClient

from scripter_server.app import create_app
from scripter_server.cli import administer
from scripter_server.db import transaction
from scripter_server.maintenance import backup, restore
from scripter_server.projects import add_invite
from scripter_server.security import now, send_mail
from scripter_server.settings import Settings

PASSWORD = "SyntheticPassphrase!2026"
OTHER = "SyntheticReplacement!2026"


def identifier():
    return str(uuid4())


def bearer(token):
    return {"Authorization": "Bearer " + token}


class Scenario:
    def __init__(self, client, settings, sent):
        self.client, self.settings, self.sent = client, settings, sent
        self.server = client.get("/v1/server").json()
        self.generation_headers = {"X-Scripter-Generation": self.server["generation"]}

    def request(self, method, path, token=None, status=200, **options):
        headers = options.pop("headers", {})
        if token:
            headers = bearer(token) | self.generation_headers | headers
        response = self.client.request(method, "/v1" + path, headers=headers, **options)
        assert response.status_code == status, (method, path, status, response.text[:300])
        return response

    def post(self, path, data, token=None, status=200):
        if path.endswith("/sync"):
            data = {"generation": self.server["generation"]} | data
        return self.request("POST", path, token, status, json=data).json()

    def login(self, email, password=PASSWORD, status=200):
        return self.post("/auth/login", {"email": email, "password": password}, status=status)

    def account(self, name):
        email = name + "@example.com"
        with transaction(self.settings, write=True) as db:
            link = add_invite(db, None, email, None, 1, 1, self.settings.origin)["link"]
        data = {"email": email, "name": name, "invitation": link.split("=")[-1]}
        self.post("/auth/register", data, status=202)
        assert self.sent[-1][:2] == (email, "verify")
        self.post("/auth/verify", {"token": self.sent[-1][2], "password": PASSWORD})
        return self.login(email) | {"email": email}

    def invite(self, project, owner, user, role, **options):
        invite = self.post(f"/projects/{project}/invites", {"role": role, "chapter_scope": "all", **options}, owner, 201)
        code = invite["link"].split("=")[-1]
        self.post("/invites/accept", {"token": code}, user)
        return invite, code

    def project(self, owner):
        pid = self.post("/projects", {"title": "Synthetic manuscript"}, owner, 201)["id"]
        live = self.post(f"/projects/{pid}/chapters", {"title": "Visible chapter"}, owner, 201)["id"]
        closed = self.post(f"/projects/{pid}/chapters", {"title": "Restricted chapter"}, owner, 201)["id"]
        return pid, live, closed

    def change(self, path, token, base, title, status=200, key=None, html="<p>Synthetic draft.</p>"):
        return self.request("PUT", path, token, status, json={
            "base_revision": base, "operation": key or identifier(), "title": title, "html": html
        }).json()


@pytest.fixture
def scenario(tmp_path):
    settings = Settings(data=tmp_path / "database")
    sent = []
    with TestClient(create_app(settings, lambda _, *mail: sent.append(mail))) as client:
        yield Scenario(client, settings, sent)


def test_registration_verification_reset_and_revocation(scenario):
    s = scenario
    denied = {"email": "new@example.com", "name": "New"}
    s.post("/auth/register", denied, status=400)
    user = s.account("writer")
    token = user["token"]
    second = s.login(user["email"])["token"]
    s.post("/auth/password", {"current": PASSWORD, "password": OTHER}, token)
    for old in (token, second):
        s.request("GET", "/auth/me", old, 401)
    s.login(user["email"], PASSWORD, 401)
    session = s.login(user["email"], OTHER)["token"]
    s.post("/auth/reset/request", {"email": user["email"]}, status=202)
    code = s.sent[-1][2]
    s.post("/auth/reset", {"token": code, "password": PASSWORD})
    s.post("/auth/reset", {"token": code, "password": OTHER}, status=400)
    s.request("GET", "/auth/me", session, 401)
    fresh = s.login(user["email"])["token"]
    s.post("/auth/logout", {}, fresh)
    s.request("GET", "/auth/me", fresh, 401)
    with transaction(s.settings) as db:
        row = db.execute("SELECT password FROM accounts WHERE id=?", (user["id"],)).fetchone()
        assert row[0].startswith("$argon2id$")
        assert db.execute("SELECT count(*) FROM sessions").fetchone()[0] == 0


def test_public_registration_option_and_rate_limit(tmp_path):
    settings = Settings(data=tmp_path, public_registration=True)
    sent = []
    with TestClient(create_app(settings, lambda _, *mail: sent.append(mail))) as client:
        s = Scenario(client, settings, sent)
        email = "synthetic-public@example.com"
        s.post("/auth/register", {"email": email, "name": "Public"}, status=202)
        s.login(email, status=401)
        token = sent[-1][2]
        s.post("/auth/verify", {"token": token, "email": "other@example.com", "password": PASSWORD}, status=400)
        s.post("/auth/verify", {"token": token, "email": email, "password": PASSWORD})
        for i in range(5):
            s.login(email, "synthetic wrong password", status=401)
        s.login(email, status=429)
        with transaction(settings) as db:
            assert email not in repr(db.execute("SELECT key FROM rate").fetchall())
        response = client.post("/v1/auth/login", json={"email": "invalid", "password": "do-not-echo"})
        assert response.status_code == 422 and "do-not-echo" not in response.text


def test_registration_code_is_address_bound_expires_and_is_single_use(tmp_path, monkeypatch):
    settings = Settings(data=tmp_path, public_registration=True)
    sent = []
    numbers = iter((1234567, 2345678))
    monkeypatch.setattr("scripter_server.accounts.randbelow", lambda _: next(numbers))
    with TestClient(create_app(settings, lambda _, *mail: sent.append(mail))) as client:
        s = Scenario(client, settings, sent)
        email = "register-code@example.com"
        registration = {"email": email, "name": "Public", "verification": "code"}
        s.post("/auth/register", registration, status=202)
        assert sent[-1] == (email, "verify-code", "01234567")
        proof = {"email": email, "code": sent[-1][2], "password": PASSWORD}
        s.login(email, status=401)
        s.post("/auth/verify", {**proof, "email": "other@example.com"}, status=400)
        with transaction(settings, write=True) as db:
            row = db.execute("SELECT digest,expires FROM registration_pending WHERE email=?", (email,)).fetchone()
            assert row["digest"].startswith("$argon2id$")
            assert now() + 3598 <= row["expires"] <= now() + 3600
            db.execute("UPDATE registration_pending SET expires=? WHERE email=?", (now(), email))
        s.post("/auth/verify", proof, status=400)
        s.post("/auth/register", registration, status=202)
        assert sent[-1] == (email, "verify-code", "02345678")
        s.post("/auth/verify", proof, status=400)
        s.post("/auth/verify", {**proof, "code": sent[-1][2]})
        s.post("/auth/verify", {**proof, "code": sent[-1][2]}, status=400)
        s.login(email)


def test_registration_and_reset_send_distinct_messages(monkeypatch):
    smtp = MagicMock()
    monkeypatch.setattr("scripter_server.security.smtplib.SMTP", lambda *args, **kwargs: smtp)
    settings = Settings(smtp_host="smtp.example.com", smtp_from="scripter@example.com")
    send_mail(settings, "writer@example.com", "verify-code", "01234567")
    send_mail(settings, "writer@example.com", "reset", "a" * 43)
    calls = smtp.__enter__.return_value.send_message.call_args_list
    registration, reset = (call.args[0] for call in calls)
    assert "Registrierungscode" in registration["Subject"]
    assert "\n01234567\n" in registration.get_content()
    assert "https://" not in registration.get_content()
    assert "Passwort zurücksetzen" in reset["Subject"]
    assert settings.origin + "/account#reset=" + "a" * 43 in reset.get_content()


def test_invitation_binding_scope_expiry_and_removal(scenario):
    s = scenario
    owner, reader, stranger = (s.account(name) for name in ("owner", "reader", "stranger"))
    pid, live, closed = s.project(owner["token"])
    root = f"/projects/{pid}"
    invite = s.post(root + "/invites", {"email": reader["email"], "role": "reader", "initial_access": "none"},
                    owner["token"], 201)
    code = invite["link"].split("=")[-1]
    pending = s.request("GET", root + "/invites", owner["token"]).text
    assert code not in pending and invite["id"] in pending
    s.post("/invites/accept", {"token": code}, stranger["token"], 400)
    s.request("GET", root + "/chapters/" + live, reader["token"], 404)
    s.post("/invites/accept", {"token": code}, reader["token"])
    s.post("/invites/accept", {"token": code}, reader["token"], 400)
    assert s.post(root + "/sync", {}, reader["token"])["chapters"] == []
    s.request("PUT", root + f"/chapters/{live}/rights/{reader['id']}", owner["token"], json={"level": "read"})
    workshop = s.request("POST", root + "/sync?show_locked=true", reader["token"], json={})
    assert workshop.json()["locked_positions"] == [1]
    assert [(row["id"], row["position"], row["level"]) for row in workshop.json()["chapters"]] == [(live, 0, 1)]
    assert closed not in workshop.text and "Restricted chapter" not in workshop.text
    s.request("POST", root + "/sync?show_locked=true", stranger["token"], 404, json={})
    s.request("GET", root + "/chapters/" + live, reader["token"])
    s.request("GET", root + "/chapters/" + closed, reader["token"], 404)
    s.request("PATCH", root + "/members/" + reader["id"], reader["token"], 403, json={"role": "author"})
    s.request("PUT", root + f"/chapters/{live}/rights/{reader['id']}", owner["token"], 400, json={"level": "edit"})
    s.request("PUT", root + f"/chapters/{live}/rights/{reader['id']}", owner["token"], json={"level": "none"})
    locked = s.request("POST", root + "/sync?show_locked=true", reader["token"], json={}).json()
    assert locked["chapters"] == [] and locked["locked_positions"] == [0, 1]
    s.request("GET", root + "/chapters/" + live, reader["token"], 404)
    old = s.post(root + "/invites", {"role": "author", "uses": 2}, owner["token"], 201)
    s.request("DELETE", root + "/members/" + reader["id"], owner["token"])
    assert s.request("GET", "/projects", reader["token"]).json() == []
    s.post("/invites/accept", {"token": old["link"].split("=")[-1]}, reader["token"], 403)
    s.request("DELETE", root + "/invites/" + old["id"], owner["token"])
    s.post("/invites/accept", {"token": old["link"].split("=")[-1]}, stranger["token"], 400)
    expired = s.post(root + "/invites", {"role": "reader"}, owner["token"], 201)
    replacement = s.post(root + "/invites/" + expired["id"] + "/rotate", {}, owner["token"])
    assert replacement["link"] != expired["link"]
    s.post("/invites/accept", {"token": expired["link"].split("=")[-1]}, stranger["token"], 400)
    with transaction(s.settings, write=True) as db:
        db.execute("UPDATE invites SET expires=0 WHERE id=?", (expired["id"],))
    s.post("/invites/accept", {"token": replacement["link"].split("=")[-1]}, stranger["token"], 400)


def test_delete_account_removes_unassigned_projects_and_promotes_successor(scenario):
    s = scenario
    owner, successor, reader = (s.account(name) for name in ("owner", "successor", "reader"))
    lost, hidden, _ = s.project(owner["token"])
    kept, visible, _ = s.project(owner["token"])
    s.invite(lost, owner["token"], reader["token"], "reader")
    s.invite(kept, owner["token"], reader["token"], "reader")
    s.invite(kept, owner["token"], successor["token"], "reader", initial_access="none")
    nomination = f"/projects/{kept}/successor"
    s.request("PUT", nomination, reader["token"], 403, json={"account": successor["id"], "confirmed": True})
    s.request("PUT", nomination, owner["token"], 422, json={"account": successor["id"], "confirmed": False})
    path = "/auth/account-deletion"
    before = s.request("GET", path, owner["token"]).json()
    s.request("PUT", nomination, owner["token"], json={"account": successor["id"], "confirmed": True})
    kept_chapter = f"/projects/{kept}/chapters/{visible}"
    s.request("GET", kept_chapter, successor["token"], 404)
    comment = identifier()
    s.post(kept_chapter + "/comments", {"id": comment, "body": "Comment to erase"}, owner["token"], 201)
    s.post(path, {"current": PASSWORD, "confirmation": before["confirmation"]}, owner["token"], 409)
    plan = s.request("GET", path, owner["token"]).json()
    s.post(path, {"current": OTHER, "confirmation": plan["confirmation"]}, owner["token"], 400)
    s.post(path, {"current": PASSWORD, "confirmation": plan["confirmation"]}, owner["token"])
    s.request("GET", "/auth/me", owner["token"], 401)
    s.login(owner["email"], status=401)
    s.request("GET", f"/projects/{lost}/chapters/{hidden}", reader["token"], 404)
    s.request("GET", kept_chapter, reader["token"])
    assert s.request("GET", f"/projects/{kept}", successor["token"]).json()["role"] == "owner"
    s.request("GET", kept_chapter + "/history", successor["token"])
    comments = s.request("GET", kept_chapter + "/comments", successor["token"]).json()["comments"]
    assert comments[0]["deleted"] and "body" not in comments[0] and comments[0]["author_name"] != "owner"
    with transaction(s.settings) as db:
        assert db.execute("SELECT id FROM accounts WHERE email=?", (owner["email"],)).fetchone() is None
        assert not db.execute("PRAGMA foreign_key_check").fetchall()


def test_admin_erasure_survives_restore_of_pre_deletion_backup(tmp_path):
    settings = Settings(data=tmp_path / "live")
    snapshot = tmp_path / "before-erasure.sqlite3"
    with TestClient(create_app(settings, lambda *_: None)) as client:
        with transaction(settings, write=True) as db:
            for name in ("first", "second"):
                administer(db, settings, Namespace(command="create-user", email=name + "@example.com",
                                                   name=name, verified=True), PASSWORD)
        s = Scenario(client, settings, [])
        first, second = (s.login(name + "@example.com") for name in ("first", "second"))
        retained, _, _ = s.project(first["token"])
        erased, _, _ = s.project(first["token"])
        s.invite(retained, first["token"], second["token"], "reader")
        # The successor designation was made after this older snapshot.
        backup(settings, snapshot)
        s.request("PUT", f"/projects/{retained}/successor", first["token"],
                  json={"account": second["id"], "confirmed": True})
        plan = s.request("GET", "/auth/account-deletion", first["token"]).json()
        with transaction(settings, write=True) as db:
            administer(db, settings, Namespace(command="delete-user", email="first@example.com",
                                               confirm=plan["confirmation"]), None)
    restore(settings, snapshot)
    with transaction(settings) as db:
        assert db.execute("SELECT owner,recovery_locked FROM projects WHERE id=?", (retained,)).fetchone()[:] == (second["id"], 1)
        assert db.execute("SELECT 1 FROM projects WHERE id=?", (erased,)).fetchone() is None
        assert db.execute("SELECT 1 FROM accounts WHERE email='first@example.com'").fetchone() is None
        assert db.execute("SELECT 1 FROM account_erasures WHERE account=?", (first["id"],)).fetchone()
        assert not db.execute("PRAGMA foreign_key_check").fetchall()


def test_emailed_successor_invitation_registers_then_grants_membership(tmp_path):
    settings = Settings(data=tmp_path, smtp_host="smtp.example.com", smtp_from="scripter@example.com")
    sent = []
    with TestClient(create_app(settings, lambda _, *mail: sent.append(mail))) as client:
        s = Scenario(client, settings, sent)
        owner = s.account("owner")
        project, chapter, _ = s.project(owner["token"])
        root = f"/projects/{project}"
        email = "new-successor@example.com"
        result = s.post(root + "/invites", {"email": email, "role": "author", "successor": True,
                                           "send_email": True}, owner["token"], 201)
        assert result["mail_queued"] is True
        assert sent[-1] == (email, "invite", result["link"], ("owner", owner["email"], "Synthetic manuscript"))
        proof = result["link"].split("=")[-1]
        assert s.post("/invites/inspect", {"token": proof}) == {
            "email": email, "title": "Synthetic manuscript", "registration_needed": True,
        }
        s.post("/auth/register", {"email": email, "name": "Successor", "verification": "code", "invitation": proof}, status=202)
        s.post("/auth/verify", {"email": email, "code": sent[-1][2], "password": PASSWORD})
        account = s.login(email)
        assert not s.post("/invites/inspect", {"token": proof})["registration_needed"]
        s.request("GET", root, account["token"], 404)
        assert s.post("/invites/accept", {"token": proof}, account["token"])["project"] == project
        s.request("GET", root + f"/chapters/{chapter}", account["token"], 404)
        plan = s.request("GET", "/auth/account-deletion", owner["token"]).json()
        assert plan["projects"][0]["successor"] == account["id"]
        s.post("/auth/account-deletion", {"current": PASSWORD, "confirmation": plan["confirmation"]}, owner["token"])
        assert s.request("GET", root, account["token"]).json()["role"] == "owner"
        s.request("GET", root + f"/chapters/{chapter}", account["token"])


def test_project_invitation_registration_requires_acceptance(scenario):
    s = scenario
    owner = s.account("owner")
    project, live, _ = s.project(owner["token"])
    invitation = s.post(f"/projects/{project}/invites", {"role": "author", "chapter_scope": "all"}, owner["token"], 201)
    token = invitation["link"].split("=")[-1]
    data = {"name": "New member", "email": "newmember@example.com", "invitation": token}
    s.post("/auth/register", data, status=202)
    s.post("/auth/register", data | {"email": "other@example.com"}, status=400)
    s.post("/auth/verify", {"token": s.sent[-1][2], "password": PASSWORD})
    member = s.login(data["email"])["token"]
    s.request("GET", f"/projects/{project}/chapters/{live}", member, 404)
    s.post("/invites/accept", {"token": token}, member)
    assert s.request("GET", f"/projects/{project}/chapters/{live}", member).json()["id"] == live


def test_all_resource_projections_and_other_project_ids(scenario):
    s = scenario
    owner, user, outsider = (s.account(name) for name in ("owner", "author", "outsider"))
    pid, live, closed = s.project(owner["token"])
    other, other_chapter, _ = s.project(outsider["token"])
    root = f"/projects/{pid}"
    chapter, secret_chapter = root + "/chapters/" + live, root + "/chapters/" + closed
    s.invite(pid, owner["token"], user["token"], "author")
    s.change(secret_chapter, owner["token"], 1, "Restricted chapter", html="<p>PROTECTED_WORD</p>")
    s.request("PUT", root + f"/chapters/{closed}/rights/{user['id']}", owner["token"], json={"level": "none"})
    visible_note, secret_note, unbound = identifier(), identifier(), identifier()
    notes = [{"id": visible_note, "title": "Public note", "chapters": [live]},
             {"id": secret_note, "title": "Private note", "chapters": [live, closed]},
             {"id": unbound, "title": "Unclassified"}]
    link = {"id": identifier(), "from": visible_note, "to": secret_note}
    s.request("PUT", root + "/board", owner["token"], json={"base_revision": 0, "notes": notes, "links": [link]})
    for name in ("", "/history", "/history?revision=1", "/comments", "/conflicts", "/presence"):
        s.request("GET", secret_chapter + name, user["token"], 404)
    s.request("GET", root + "/chapters/" + other_chapter, user["token"], 404)
    s.request("GET", f"/projects/{other}/chapters/{other_chapter}", user["token"], 404)
    s.request("GET", chapter, outsider["token"], 404)
    assert s.request("GET", root + "/search?q=PROTECTED_WORD", user["token"]).json() == []
    assert s.request("GET", root + "/board", user["token"]).json() == {
        "notes": [notes[0] | {"body": "", "when": "", "order": 1, "color": "sand", "x": 0, "y": 0}], "links": [],
    }
    asset = identifier()
    material = root + "/materials/" + asset
    s.request("PUT", material, owner["token"], 201, headers={"X-Material-Name": "fixture.txt"}, content=b"synthetic attachment")
    s.request("GET", material, user["token"], 404)
    s.request("PUT", material + "/scope", owner["token"], 400, json={"chapters": [other_chapter]})
    s.request("PUT", material + "/scope", owner["token"], json={"chapters": [live, closed]})
    s.request("GET", material, user["token"], 404)
    s.request("PUT", material + "/scope", owner["token"], json={"chapters": [live]})
    assert s.request("GET", material, user["token"]).content == b"synthetic attachment"
    result = s.post(root + "/sync", {"known": {closed: [1, 0], live: [1, 0]}}, user["token"])
    assert result["remove"] == [closed]
    assert [chapter["id"] for chapter in result["chapters"]] == [live]
    assert not result["chapters"][0]["changed"]
    exported = s.request("GET", root + "/export.scrpt", user["token"]).content
    with ZipFile(BytesIO(exported)) as archive:
        manifest = archive.read("roman.json").decode()
        assert all(value not in manifest for value in (closed, other_chapter, "PROTECTED_WORD", "Private note", unbound))
        assert archive.read("Material/" + asset + ".txt") == b"synthetic attachment"


def test_concurrent_updates_keep_losing_draft_and_comments(scenario):
    s = scenario
    owner, writer, editor = (s.account(name) for name in ("owner", "writer", "editor"))
    pid, live, _ = s.project(owner["token"])
    root = f"/projects/{pid}"
    chapter = root + "/chapters/" + live
    s.invite(pid, owner["token"], writer["token"], "author")
    s.invite(pid, owner["token"], editor["token"], "editor")
    comment = identifier()
    comment_data = {"id": comment, "body": "Synthetic comment", "color": "blue"}
    with ThreadPoolExecutor(2) as pool:
        def update(user, title, operation):
            return s.client.put("/v1" + chapter, headers=bearer(user["token"]) | s.generation_headers,
                                json={"base_revision": 1, "operation": operation, "title": title, "html": "<p>text</p>"})

        first, second = identifier(), identifier()
        operations = [(owner, "First author", first), (writer, "Second author", second)]
        results = list(pool.map(lambda args: update(*args), operations))
    assert sorted(result.status_code for result in results) == [200, 409]
    loser_index = 0 if results[0].status_code == 409 else 1
    loser = operations[loser_index]
    replay = update(*loser)
    assert replay.status_code == 409 and replay.json() == results[loser_index].json()
    assert len(s.request("GET", chapter + "/conflicts", loser[0]["token"]).json()) == 1
    s.post(chapter + "/comments", comment_data, editor["token"], 201)
    s.post(chapter + "/comments", comment_data, editor["token"], 201)
    reply = identifier()
    s.post(chapter + "/comments", {"id": reply, "parent": comment, "body": "Synthetic reply"}, writer["token"], 201)
    s.change(chapter, writer["token"], 2, "Third author")
    s.change(chapter, editor["token"], 3, "Blocked change", 403)
    s.request("PUT", chapter + "/comments/" + comment, writer["token"], 403,
              json={"base_revision": 1, "body": "Unauthorized edit"})
    s.request("PUT", chapter + "/comments/" + comment, editor["token"],
              json={"base_revision": 1, "body": "Resolved comment", "resolved": True})
    s.request("PUT", chapter + "/comments/" + comment, editor["token"], 409,
              json={"base_revision": 1, "body": "Stale edit"})
    s.request("DELETE", chapter + f"/comments/{comment}?base_revision=2", editor["token"], 204)
    stored = s.request("GET", chapter + "/comments", writer["token"]).json()
    assert stored["revision"] == 4 and len(stored["comments"]) == 2
    assert next(item for item in stored["comments"] if item["id"] == reply)["body"] == "Synthetic reply"
    assert next(item for item in stored["comments"] if item["id"] == comment)["deleted"]
    data = {"base_revision": 3, "operation": identifier()}
    s.post(chapter + "/history/1/restore", data, owner["token"])
    assert s.post(chapter + "/history/1/restore", data, owner["token"])["revision"] == 4
    s.request("PUT", chapter + f"/rights/{writer['id']}", owner["token"], json={"level": "none"})
    assert update(writer, "Offline queued", second).status_code == 404
    assert s.request("GET", chapter, owner["token"]).json()["title"] == "Visible chapter"


def make_archive():
    project_chapter, asset, comment, note = (identifier() for _ in range(4))
    manuscript = (f'<p><strong>Synthetischer Text.</strong> <span data-comment-id="{comment}" '
                  'style="background-color: rgb(255, 234, 151)">Markierung</span></p>')
    document = {
        "version": 1, "title": "Synthetic SCRPT", "author": "Synthetic author",
        "category": "fantasy", "accent": "ocean", "active": project_chapter,
        "settings": {"font": "Courier Prime", "size": 11, "zoom": 110, "theme": "dark"},
        "speechRules": [], "storyLinks": [],
        "storyboard": [{"id": note, "title": "Fixture", "chapters": [project_chapter]}],
        "assets": [{"id": asset, "name": "Fixture.txt", "kind": "text", "file": asset + ".txt",
                    "transcript": {"segments": [{"start": 0, "end": 1, "text": "synthetic"}]}}],
        "chapters": [{"id": project_chapter, "title": "Fixture chapter", "html": manuscript, "intent": "Goal",
                      "goal": 1500, "comments": [{"id": comment, "body": "Keep me", "color": "rose",
                                                  "quote": "Markierung", "resolved": True, "replies": ["A", "B"]}]}],
    }
    blob = BytesIO()
    with ZipFile(blob, "w") as archive:
        archive.writestr("roman.json", json.dumps(document))
        archive.writestr("Material/", b"")
        archive.writestr("Material/" + asset + ".txt", b"fixture file")
    return blob.getvalue(), document


def test_archive_roundtrip_and_reject_invalid_entries(scenario):
    s = scenario
    owner = s.account("owner")["token"]
    original, document = make_archive()
    key = identifier()
    request = {"headers": {"Idempotency-Key": key}, "content": original}
    imported = s.request("POST", "/projects/import", owner, 201, **request).json()["id"]
    assert s.request("POST", "/projects/import", owner, 201, **request).json()["id"] == imported
    result = s.request("GET", f"/projects/{imported}/export.scrpt", owner)
    with ZipFile(BytesIO(result.content)) as archive:
        snapshot = json.loads(archive.read("roman.json"))
        for key in ("title", "author", "accent", "category", "settings", "assets", "active"):
            assert snapshot[key] == document[key]
        for key, value in document["chapters"][0].items():
            assert snapshot["chapters"][0][key] == value
        assert archive.read("Material/" + document["assets"][0]["file"]) == b"fixture file"
    invalid = BytesIO()
    with ZipFile(invalid, "w") as archive:
        archive.writestr("roman.json", json.dumps(document))
        archive.writestr("../outside", b"invalid archive path")
    s.request("POST", "/projects/import", owner, 422, headers={"Idempotency-Key": identifier()}, content=invalid.getvalue())
    assert len(s.request("GET", "/projects", owner).json()) == 1


def test_formatted_html_is_cleaned_and_input_is_bounded(scenario):
    s = scenario
    owner = s.account("owner")["token"]
    project, chapter, _ = s.project(owner)
    path = f"/projects/{project}/chapters/{chapter}"
    markup = '<p><b>Text</b> <img src="https://example.com/image.png" alt="external"><a href="data:text/plain,abc">link</a></p>'
    s.change(path, owner, 1, "Formatting", html=markup)
    cleaned = s.request("GET", path, owner).json()["html"]
    assert "<b>Text</b>" in cleaned and "src=" not in cleaned and "href=" not in cleaned
    s.request("PUT", f"/projects/{project}/materials/{identifier()}", owner, 415,
              headers={"X-Material-Name": "program.exe"}, content=b"synthetic prohibited format")
    response = s.client.post("/v1/projects", headers=bearer(owner), content=b"x" * (6 * 1024**2 + 1))
    assert response.status_code == 413


def test_backup_restore_roundtrip(scenario, tmp_path):
    s = scenario
    user = s.account("owner")
    project, chapter, _ = s.project(user["token"])
    path = f"/projects/{project}/chapters/{chapter}"
    s.change(path, user["token"], 1, "Saved at revision two")
    target = tmp_path / "backup.sqlite3"
    backup(s.settings, target)
    assert target.stat().st_mode & 0o777 == 0o600
    with pytest.raises(RuntimeError, match="Stop the Scripter API"):
        restore(s.settings, target)
    restored = replace(s.settings, data=tmp_path / "restored")
    restore(restored, target)
    with TestClient(create_app(restored)) as client:
        recovered = Scenario(client, restored, [])
        recovered.request("GET", "/auth/me", user["token"], 401)
        recovered.login(user["email"], status=401)
        with transaction(restored, write=True) as db:
            administer(db, restored, Namespace(command="recover-user", email=user["email"]), OTHER)
            administer(db, restored, Namespace(command="release-project", project=project,
                       owner_email=user["email"], confirm_title="Synthetic manuscript"), None)
        token = recovered.login(user["email"], OTHER)["token"]
        assert recovered.request("GET", path, token).json()["title"] == "Saved at revision two"
        assert len(recovered.request("GET", path + "/history", token).json()) == 2

def test_owner_order_and_delete_only_changes_visible_projection(scenario):
    s = scenario
    owner, reader = s.account("owner"), s.account("reader")
    pid, live, next_chapter = s.project(owner["token"])
    root = f"/projects/{pid}"
    s.invite(pid, owner["token"], reader["token"], "reader")
    state = s.post(root + "/sync", {}, owner["token"])
    order = {"base_revision": state["order_revision"], "chapters": [next_chapter, live]}
    s.request("PUT", root + "/chapter-order", reader["token"], 403, json=order)
    changed = s.request("PUT", root + "/chapter-order", owner["token"], json=order).json()
    assert s.request("PUT", root + "/chapter-order", owner["token"], json=order).json() == changed
    s.request("PUT", root + "/chapter-order", owner["token"], 409, json=order | {"chapters": [live, next_chapter]})
    assert [row["id"] for row in s.post(root + "/sync", {}, reader["token"])["chapters"]] == [next_chapter, live]
    s.request("DELETE", root + f"/chapters/{next_chapter}?base_revision=2", owner["token"], 409)
    s.request("DELETE", root + f"/chapters/{next_chapter}?base_revision=1", owner["token"])
    view = s.post(root + "/sync", {"known": {next_chapter: [1, 0]}}, reader["token"])
    assert view["remove"] == [next_chapter] and [row["id"] for row in view["chapters"]] == [live]


def test_retry_of_success_after_lost_response_and_revocation(scenario):
    s = scenario
    owner, writer = s.account("owner"), s.account("writer")
    pid, chapter, _ = s.project(owner["token"])
    s.invite(pid, owner["token"], writer["token"], "author")
    path = f"/projects/{pid}/chapters/{chapter}"
    key = identifier()
    first = s.change(path, writer["token"], 1, "Saved offline", key=key)
    assert first == s.change(path, writer["token"], 1, "Saved offline", key=key) == {"revision": 2}
    assert len(s.request("GET", path + "/history", writer["token"]).json()) == 2
    s.change(path, writer["token"], 1, "Changed payload", 409, key=key)
    s.request("DELETE", f"/projects/{pid}/members/{writer['id']}", owner["token"])
    s.change(path, writer["token"], 1, "Saved offline", 404, key=key)
    assert s.request("GET", path, owner["token"]).json()["revision"] == 2


def test_presence_and_browser_session_boundaries(scenario):
    s = scenario
    owner, author = s.account("owner"), s.account("author")
    pid, chapter, _ = s.project(owner["token"])
    root = f"/projects/{pid}/chapters/{chapter}"
    s.invite(pid, owner["token"], author["token"], "author")
    assert s.post(root + "/presence", {}, author["token"]) == {"expires_in": 60}
    assert s.request("GET", root + "/presence", owner["token"]).json() == [{"id": author["id"], "name": "author"}]
    s.request("PUT", root + "/rights/" + author["id"], owner["token"], json={"level": "read"})
    s.post(root + "/presence", {}, author["token"], 403)
    assert s.request("GET", root + "/presence", owner["token"]).json() == []
    page = s.client.get("/account")
    assert page.status_code == 200 and page.headers["cache-control"] == "no-store"
    assert "frame-ancestors 'none'" in page.headers["content-security-policy"]
    assert s.client.get("/account.js").status_code == 200
    assert not page.headers.get("set-cookie")


def test_registration_tokens_are_digest_only_and_disable_is_immediate(scenario):
    s = scenario
    user = s.account("writer")
    raw = user["token"]
    from scripter_server.security import digest

    with transaction(s.settings, write=True) as db:
        row = db.execute("SELECT digest FROM sessions WHERE account=?", (user["id"],)).fetchone()
        assert row[0] == digest(raw) and row[0] != raw
        db.execute("UPDATE accounts SET disabled=1 WHERE id=?", (user["id"],))
    s.request("GET", "/auth/me", raw, 401)
    s.login(user["email"], status=401)
