from argparse import Namespace
from dataclasses import replace
from io import BytesIO
import json
import sqlite3
from zipfile import ZipFile

import pytest
from fastapi.testclient import TestClient
from starlette.requests import Request

from scripter_server.app import create_app
from scripter_server.cli import administer
from scripter_server.db import MIGRATIONS, transaction
from scripter_server.maintenance import backup, restore
from scripter_server.projects import add_invite
from scripter_server.security import PASSWORD as hasher, now, uid
from scripter_server.settings import Settings

from test_server import OTHER, PASSWORD, Scenario, bearer, identifier, make_archive, scenario


def registration_invite(s, email=None):
    with transaction(s.settings, write=True) as db:
        item = add_invite(db, None, email, None, 1, 1, s.settings.origin)
    return item["link"].split("=")[-1]


def registration_start(s, email, invitation, status=202):
    return s.post("/auth/register", {"email": email, "name": "Synthetic", "invitation": invitation}, status=status)


def test_email_proof_never_activates_a_legacy_password(scenario):
    s = scenario
    email = "preexisting@example.com"
    attack_hash = hasher.hash(PASSWORD)
    with transaction(s.settings, write=True) as db:
        db.execute("INSERT INTO accounts(id,email,name,password,verified) VALUES(?,?,?,?,0)",
                   (uid(), email, "Legacy provisional name", attack_hash))
    invitation = registration_invite(s, email)
    s.post("/auth/register", {"email": email, "name": "Synthetic", "password": PASSWORD,
                              "invitation": invitation}, status=422)
    registration_start(s, email, invitation)
    proof = s.sent[-1][2]
    s.post("/auth/verify", {"token": proof}, status=422)
    s.login(email, status=401)
    with transaction(s.settings) as db:
        assert tuple(db.execute("SELECT verified,password FROM accounts WHERE email=?", (email,)).fetchone()) == (0, attack_hash)
    s.post("/auth/verify", {"token": proof, "password": OTHER, "name": "Proven owner"})
    assert s.login(email, OTHER)["name"] == "Proven owner"
    s.login(email, status=401)
    s.post("/auth/verify", {"token": proof, "password": PASSWORD}, status=400)


def test_pending_registration_seats_expire_and_revocation_releases_them(scenario):
    s = scenario
    owner = s.account("seat-owner")["token"]
    member = s.account("seat-member")["token"]
    project, live, _ = s.project(owner)
    root = f"/projects/{project}/invites"
    invitation = s.post(root, {}, owner, 201)
    code = invitation["link"].split("=")[-1]
    first = "pending-one@example.com"
    second = "pending-two@example.com"
    registration_start(s, first, code)
    first_proof = s.sent[-1][2]
    registration_start(s, second, code, 400)
    s.post("/invites/accept", {"token": code}, member, 400)
    with transaction(s.settings, write=True) as db:
        db.execute("UPDATE registration_pending SET expires=? WHERE email=?", (now() - 1, first))
    registration_start(s, second, code)
    s.post("/auth/verify", {"token": first_proof, "password": PASSWORD}, status=400)
    second_proof = s.sent[-1][2]
    s.post("/auth/verify", {"token": second_proof, "password": PASSWORD})
    verified = s.login(second)["token"]
    s.request("GET", f"/projects/{project}/chapters/{live}", verified, 404)
    s.post("/invites/accept", {"token": code}, member, 400)
    s.request("DELETE", root + "/" + invitation["id"], owner)
    with transaction(s.settings) as db:
        assert db.execute("SELECT count(*) FROM registration_pending WHERE invite=?", (invitation["id"],)).fetchone()[0] == 0
    s.post("/invites/accept", {"token": code}, verified, 400)


def review_args(project, email):
    return Namespace(command="release-project", project=project,
                     owner_email=email, confirm_title="Synthetic manuscript")


def test_restore_holds_access_and_rejects_stale_offline_retries(tmp_path):
    settings = Settings(data=tmp_path / "live", public_registration=True)
    sent = []
    snapshot = tmp_path / "snapshot.sqlite3"
    with TestClient(create_app(settings, lambda _, *mail: sent.append(mail))) as client:
        before = Scenario(client, settings, sent)
        owner, former, disabled = (before.account(name) for name in ("recover-owner", "recover-former", "recover-disabled"))
        project, chapter, _ = before.project(owner["token"])
        root = f"/projects/{project}"
        path = root + "/chapters/" + chapter
        for member in (former, disabled):
            before.invite(project, owner["token"], member["token"], "reader")
        invite = before.post(root + "/invites", {}, owner["token"], 201)["link"].split("=")[-1]
        backup(settings, snapshot)
        newer = before.account("recover-newly-disabled")
        newly_removed = before.account("recover-newly-removed")
        before.invite(project, owner["token"], newly_removed["token"], "reader")
        before.request("DELETE", root + "/members/" + former["id"], owner["token"])
        before.request("DELETE", root + "/members/" + newly_removed["id"], owner["token"])
        with transaction(settings, write=True) as db:
            for user in (disabled, newer):
                administer(db, settings, Namespace(command="disable-user", email=user["email"]), None)
        before.change(path, owner["token"], 1, "Newer live chapter")
        before.change(path, owner["token"], 1, "Preserved offline conflict", 409)
        before.post("/auth/password", {"current": PASSWORD, "password": OTHER}, owner["token"])
    prior = restore(settings, snapshot)
    with sqlite3.connect(prior) as db:
        assert "Newer live chapter" in db.execute("SELECT payload FROM chapters WHERE id=?", (chapter,)).fetchone()[0]
        assert "Preserved offline conflict" in db.execute("SELECT payload FROM conflicts").fetchone()[0]
    recovered_mail = []
    with TestClient(create_app(settings, lambda _, *mail: recovered_mail.append(mail))) as client:
        s = Scenario(client, settings, recovered_mail)
        assert s.server["id"] == before.server["id"]
        assert s.server["generation"] != before.server["generation"]
        assert s.server["restored_at"]
        s.request("GET", "/auth/me", former["token"], 401)
        s.login(owner["email"], status=401)
        s.login(owner["email"], OTHER, status=401)
        registration_start(s, newer["email"], None)
        assert not recovered_mail
        with transaction(settings, write=True) as db:
            assert db.execute("SELECT count(*) FROM invites").fetchone()[0] == 0
            assert db.execute("SELECT count(*) FROM members").fetchone()[0] == 0
            with pytest.raises(ValueError):
                administer(db, settings, review_args(project, owner["email"]), None)
            for user in (disabled, newer):
                with pytest.raises(ValueError, match="weiterhin gesperrt"):
                    administer(db, settings, Namespace(command="recover-user", email=user["email"]), OTHER)
            for user in (owner, former, newly_removed):
                administer(db, settings, Namespace(command="recover-user", email=user["email"]), OTHER)
        owner_token = s.login(owner["email"], OTHER)["token"]
        former_token = s.login(former["email"], OTHER)["token"]
        newly_removed_token = s.login(newly_removed["email"], OTHER)["token"]
        s.request("GET", path, owner_token, 404)
        with transaction(settings, write=True) as db:
            administer(db, settings, review_args(project, owner["email"]), None)
        s.request("GET", path, former_token, 404)
        assert s.request("GET", root, owner_token).json()["lifecycle"] == "archived"
        s.request("PUT", root + "/archive", owner_token, json={"base_revision": 1, "archived": False})
        s.post("/invites/accept", {"token": invite}, former_token, 400)
        broad_invite = s.post(root + "/invites", {"chapter_scope": "all"}, owner_token, 201)["link"].split("=")[-1]
        s.post("/invites/accept", {"token": broad_invite}, newly_removed_token, 403)
        queued_draft = {"base_revision": 1, "title": "Local draft kept by client", "operation": identifier()}
        no_generation = client.put("/v1" + path, headers=bearer(owner_token), json=queued_draft)
        assert no_generation.status_code == 428
        stale = s.request("PUT", path, owner_token, 409, json=queued_draft, headers=before.generation_headers)
        assert stale.json()["detail"] == {"code": "generation_changed", **s.server}
        assert s.request("GET", path, owner_token).json()["revision"] == 1
        sync = s.post(root + "/sync", {"generation": before.server["generation"], "known": {chapter: [1, 0]}}, owner_token)
        assert sync["server"] == s.server and sync["reset"] and sync["chapters"][0]["changed"]
        s.request("PUT", path, owner_token, json=queued_draft)
        assert s.request("GET", path, owner_token).json()["title"] == "Local draft kept by client"


def test_v1_snapshot_migrates_on_copy(tmp_path):
    old = tmp_path / "v1.sqlite3"
    with sqlite3.connect(old) as db:
        db.executescript((MIGRATIONS / "001_initial.sql").read_text())
        db.execute("PRAGMA user_version=1")
        db.execute("INSERT INTO accounts(id,email,name,password,verified) VALUES(?,?,?,?,1)",
                   (uid(), "old@example.com", "Old synthetic", hasher.hash(PASSWORD)))
    settings = Settings(data=tmp_path / "new")
    assert restore(settings, old) is None
    with sqlite3.connect(old) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == 1
    with TestClient(create_app(settings)) as client:
        s = Scenario(client, settings, [])
        assert s.server["restored_at"] is not None
        s.login("old@example.com", status=401)


def test_backup_requires_an_existing_database(tmp_path):
    settings = Settings(data=tmp_path / "uninitialized")
    target = tmp_path / "snapshot.sqlite3"
    with pytest.raises(FileNotFoundError):
        backup(settings, target)
    assert not settings.database.exists()
    assert not target.exists()


def test_restore_refuses_snapshot_of_another_server(tmp_path):
    live = Settings(data=tmp_path / "live")
    other = Settings(data=tmp_path / "other")
    with TestClient(create_app(live)) as client:
        identity = client.get("/v1/server").json()
    source = tmp_path / "other.sqlite3"
    with TestClient(create_app(other)):
        backup(other, source)
    with pytest.raises(ValueError, match="another Scripter server"):
        restore(live, source)
    assert set(tmp_path.glob("*.sqlite3")) == {source}
    with TestClient(create_app(live)) as client:
        assert client.get("/v1/server").json() == identity


def test_deleted_chapter_notes_roundtrip_without_disclosure(scenario):
    s = scenario
    owner, reader = (s.account(name)["token"] for name in ("board-owner", "board-reader"))
    project, live, deleted = s.project(owner)
    root = f"/projects/{project}"
    s.invite(project, owner, reader, "reader")
    hidden, public = identifier(), identifier()
    link = {"id": identifier(), "from": hidden, "to": public, "color": "green"}
    s.request("PUT", root + "/board", owner, json={"base_revision": 0, "notes": [
        {"id": hidden, "title": "Private connection", "chapters": [live, deleted]},
        {"id": public, "title": "Visible connection", "chapters": [live]},
    ], "links": [link]})
    s.request("DELETE", root + f"/chapters/{deleted}?base_revision=1", owner)
    member_export = s.request("GET", root + "/export.scrpt", reader)
    with ZipFile(BytesIO(member_export.content)) as archive:
        manifest = json.loads(archive.read("roman.json"))
        assert [note["id"] for note in manifest["storyboard"]] == [public]
        assert manifest["storyLinks"] == []
    exported = s.request("GET", root + "/export.scrpt", owner)
    with ZipFile(BytesIO(exported.content)) as archive:
        manifest = json.loads(archive.read("roman.json"))
        assert {note["id"]: note["chapters"] for note in manifest["storyboard"]} == {hidden: [], public: [live]}
        assert manifest["storyLinks"] == [link]
    imported = s.request("POST", "/projects/import", owner, 201, content=exported.content,
                         headers={"Idempotency-Key": identifier()}).json()["id"]
    s.invite(imported, owner, reader, "reader")
    assert [note["id"] for note in s.request("GET", f"/projects/{imported}/board", reader).json()["notes"]] == [public]


def test_owner_can_edit_board_without_losing_deleted_chapter_protection(scenario):
    s = scenario
    owner, reader = (s.account(name)["token"] for name in ("board-editor", "board-viewer"))
    project, live, retired = s.project(owner)
    root = f"/projects/{project}"
    board = root + "/board"
    note = {"id": identifier(), "title": "Synthetic", "chapters": [live, retired]}
    s.invite(project, owner, reader, "reader")
    s.request("PUT", board, owner, json={"base_revision": 0, "notes": [note]})
    s.request("DELETE", root + f"/chapters/{retired}?base_revision=1", owner)
    changed = note | {"body": "Additional planning"}
    s.request("PUT", board, owner, json={"base_revision": 1, "notes": [changed]})
    conflict = s.request("PUT", board, owner, 409, json={
        "base_revision": 2, "notes": [changed | {"chapters": [live]}],
    })
    assert conflict.json()["detail"] == "board_deleted_reference"
    s.request("PUT", board, owner, 400, json={
        "base_revision": 2, "notes": [changed, {"id": identifier(), "chapters": [retired]}],
    })
    visible = s.request("GET", board, owner).json()
    assert visible["revision"] == 2 and visible["notes"][0]["body"] == "Additional planning"
    assert s.request("GET", board, reader).json() == {"notes": [], "links": []}


def test_archive_rejects_malformed_collections_without_partial_import(scenario):
    s = scenario
    owner = s.account("import-structures")["token"]
    _, original = make_archive()
    chapter = original["chapters"][0]
    comment = chapter["comments"][0]
    document = original | {"assets": []}
    cases = (
        (document | {"assets": {}}, 422),
        (document | {"settings": {"margins": float("inf")}}, 422),
        (document | {"chapters": [chapter | {"comments": [comment | {"replies": "a reply"}]}]}, 422),
        (document | {"chapters": [chapter | {"comments": [comment | {"replies": ["A"] * 1000}]}]}, 413),
    )
    for manifest, status in cases:
        output = BytesIO()
        with ZipFile(output, "w") as archive:
            archive.writestr("roman.json", json.dumps(manifest))
        s.request("POST", "/projects/import", owner, status, content=output.getvalue(),
                  headers={"Idempotency-Key": identifier()})
    assert s.request("GET", "/projects", owner).json() == []


def test_streamed_scrpt_limits_are_shared_by_import_and_export(tmp_path, monkeypatch):
    settings = Settings(data=tmp_path / "db", body_limit=2048, file_limit=2048,
                        manifest_limit=2048, project_limit=20000)
    original, document = make_archive()
    original_body = Request.body

    async def require_stream(self):
        if self.url.path.endswith("/import") or self.method == "PUT" and "/materials/" in self.url.path:
            pytest.fail("binary uploads must use Request.stream()")
        return await original_body(self)

    def packed(manifest, attachment):
        buffer = BytesIO()
        with ZipFile(buffer, "w") as archive:
            archive.writestr("roman.json", json.dumps(manifest))
            archive.writestr("Material/" + document["assets"][0]["file"], attachment)
        return buffer.getvalue()

    monkeypatch.setattr(Request, "body", require_stream)
    sent = []
    with TestClient(create_app(settings, lambda _, *mail: sent.append(mail))) as client:
        s = Scenario(client, settings, sent)
        owner = s.account("stream-owner")["token"]

        def upload(blob, status=201):
            chunks = (blob[offset:offset + 250] for offset in range(0, len(blob), 250))
            return s.request("POST", "/projects/import", owner, status, content=chunks,
                             headers={"Idempotency-Key": identifier()})

        valid = packed(document, b"x" * settings.file_limit)
        assert len(valid) > settings.body_limit
        imported = upload(valid).json()["id"]
        root = f"/projects/{imported}"
        exported = s.request("GET", root + "/export.scrpt", owner)
        upload(exported.content)
        upload(packed(document, b"x" * (settings.file_limit + 1)), 413)
        upload(packed(document | {"extra": "x" * settings.manifest_limit}, b"x"), 413)
        too_many = BytesIO()
        with ZipFile(too_many, "w") as archive:
            for index in range(1003):
                archive.writestr(str(index), b"")
        upload(too_many.getvalue(), 413)
        chapter = document["chapters"][0]["id"]
        s.change(root + "/chapters/" + chapter, owner, 1, "Long chapter", html="<p>" + "x" * 1500 + "</p>")
        s.request("GET", root + "/export.scrpt", owner, 413)
        assert not list(settings.spool.iterdir())


def test_rate_limit_has_bounded_rows_and_expires(tmp_path, monkeypatch):
    clock = [1801]
    monkeypatch.setattr("scripter_server.security.now", lambda: clock[0])
    settings = Settings(data=tmp_path / "rate")
    with TestClient(create_app(settings)) as client:
        def attempt(index):
            return client.post("/v1/auth/reset/request", json={"email": f"synthetic-{index}@example.com"},
                               headers={"X-Forwarded-For": f"192.0.2.{index % 250}"})

        def rows():
            with transaction(settings) as db:
                return db.execute("SELECT count(*) FROM rate").fetchone()[0]

        for index in range(60):
            assert attempt(index).status_code == 202
        assert rows() == 62
        for index in range(60, 110):
            assert attempt(index).status_code == 429
        assert rows() == 62
        clock[0] += 900
        assert attempt(0).status_code == 202 and rows() == 3
    settings = replace(settings, data=tmp_path / "cap", rate_row_limit=4, rate_global_limit=30)
    with TestClient(create_app(settings)) as client:
        assert attempt(0).status_code == attempt(1).status_code == 202
        assert attempt(2).status_code == 429 and rows() == 4
        clock[0] += 900
        assert attempt(2).status_code == 202 and rows() == 3


def test_project_lifecycle_and_chapter_undelete(scenario):
    s = scenario
    owner, member = (s.account(name)["token"] for name in ("manage-owner", "manage-writer"))
    project, chapter, _ = s.project(owner)
    root = f"/projects/{project}"
    path = root + "/chapters/" + chapter
    s.invite(project, owner, member, "author")
    edit = {"base_revision": 1, "title": "Renamed", "author": "New byline", "book": {"font": "Courier Prime"}}
    s.request("PATCH", root, member, 403, json=edit)
    s.request("PATCH", root, owner, json=edit)
    s.request("PATCH", root, owner, 409, json=edit)
    details = s.request("GET", root, member).json()
    assert (details["title"], details["author"], details["book"]) == ("Renamed", "New byline", {"font": "Courier Prime"})
    s.request("DELETE", path + "?base_revision=1", owner)
    s.request("GET", path, member, 404)
    s.request("GET", root + "/deleted-chapters", member, 403)
    deleted = s.request("GET", root + "/deleted-chapters", owner).json()[0]
    restore_chapter = {"base_revision": deleted["revision"], "operation": identifier()}
    s.post(path + "/restore", restore_chapter, member, 403)
    result = s.post(path + "/restore", restore_chapter, owner)
    assert result == s.post(path + "/restore", restore_chapter, owner)
    assert s.request("GET", path, member).json()["revision"] == deleted["revision"] + 1
    s.request("DELETE", root, owner, 409, json={"base_revision": 2, "confirm_title": "Renamed"})
    s.request("PUT", root + "/archive", owner, json={"base_revision": 2, "archived": True})
    s.change(path, member, result["revision"], "Blocked", 409)
    s.request("GET", path, member)
    s.request("DELETE", root, owner, 409, json={"base_revision": 3, "confirm_title": "Wrong title"})
    s.request("DELETE", root, owner, json={"base_revision": 3, "confirm_title": "Renamed"})
    s.request("GET", path, member, 404)
    assert s.request("GET", "/projects", owner).json() == []
    assert s.request("GET", "/projects?include_deleted=true", owner).json()[0]["lifecycle"] == "deleted"
    s.post(root + "/restore", {"base_revision": 4, "confirm_title": "Renamed"}, owner)
    s.request("PUT", root + "/archive", owner, json={"base_revision": 5, "archived": False})
    assert s.request("GET", path, member).json()["title"] == "Visible chapter"


def test_invitation_scopes_and_member_default_caps(scenario):
    s = scenario
    owner, empty, selected, all_chapters = (s.account(name) for name in ("scope-owner", "scope-none", "scope-few", "scope-all"))
    token = owner["token"]
    project, live, closed = s.project(token)
    root = f"/projects/{project}"
    created = s.post(root + "/invites", {"role": "author"}, token, 201)
    s.post("/invites/accept", {"token": created["link"].split("=")[-1]}, empty["token"])
    s.invite(project, token, selected["token"], "editor", chapter_scope="selected", chapters={live: "comment"})
    s.invite(project, token, all_chapters["token"], "reader", chapter_scope="all")
    future = s.post(root + "/chapters", {"title": "Later chapter"}, token, 201)["id"]

    def rights(user):
        return {chapter["id"]: chapter["level"] for chapter in s.post(root + "/sync", {}, user["token"])["chapters"]}

    assert rights(empty) == {}
    assert rights(selected) == {live: 2}
    assert rights(all_chapters) == {live: 1, closed: 1, future: 1}
    default = root + "/members/" + selected["id"] + "/default-right"
    s.request("PUT", default, selected["token"], 403, json={"level": "read"})
    s.request("PUT", default, token, 400, json={"level": "edit"})
    s.request("PUT", default, token, json={"level": "read"})
    assert rights(selected) == {live: 2, closed: 1, future: 1}
    s.request("PUT", default, token, json={"level": "none"})
    assert rights(selected) == {live: 2}


def test_material_replace_and_delete_keep_previous_bytes(scenario):
    s = scenario
    owner, user = (s.account(name)["token"] for name in ("asset-owner", "asset-reader"))
    project, live, _ = s.project(owner)
    s.invite(project, owner, user, "author")
    root = f"/projects/{project}/materials"
    path = root + "/" + identifier()
    options = {"headers": {"X-Material-Name": "Synthetic.txt"}, "content": b"First"}
    assert s.request("PUT", path, owner, 201, **options).json()["revision"] == 1
    s.request("PUT", path + "/scope", owner, json={"chapters": [live]})
    options["content"] = b"Second"
    s.request("PUT", path, owner, 409, **options)
    s.request("PUT", path + "?base_revision=1", user, 403, **options)
    assert s.request("PUT", path + "?base_revision=1", owner, 201, **options).json()["revision"] == 2
    assert s.request("GET", path, user).content == b"Second"
    s.request("DELETE", path + "?base_revision=1", owner, 409)
    s.request("DELETE", path + "?base_revision=2", user, 403)
    s.request("DELETE", path + "?base_revision=2", owner, 204)
    assert s.request("GET", root, user).json() == []
    s.request("GET", path, user, 404)
    s.request("GET", path + "/revisions/1", user, 403)
    assert s.request("GET", path + "/revisions/1", owner).content == b"First"
    assert s.request("GET", path + "/revisions/2", owner).content == b"Second"
    assert s.request("GET", path + "/revisions", owner).json()["current"]["deleted"]
