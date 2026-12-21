from fastapi import APIRouter, BackgroundTasks, Query, Request
from fastapi.responses import JSONResponse

from . import models
from .accounts import deliver, invite_capacity, valid_invite
from .db import transaction
from .documents import chapter_payload, dump, quota, search_text, unpack
from .policy import LEVELS, ROLES, chapter_access, check_dependencies, membership, readable_chapters
from .security import authorized, digest, error, identity, now, rate_limit, secret, uid

router = APIRouter(prefix="/v1")


def config(request):
    return request.app.state.settings


def add_project(db, owner, title, metadata):
    if db.execute("SELECT count(*) FROM projects WHERE owner=?", (owner,)).fetchone()[0] >= 100:
        error(429, "project_count")
    identifier = uid()
    db.execute("INSERT INTO projects(id,owner,title,metadata,created) VALUES(?,?,?,?,?)",
               (identifier, owner, title, dump(metadata), now()))
    return identifier


def add_chapter(db, project, chapter, position, payload, author):
    text = dump(payload)
    db.execute("INSERT INTO chapters(project,id,position,title,payload) VALUES(?,?,?,?,?)",
               (project, chapter, position, payload["title"], text))
    db.execute("INSERT INTO revisions VALUES(?,?,?,?,?,?)", (project, chapter, 1, text, author, now()))
    db.execute("UPDATE projects SET order_revision=order_revision+1 WHERE id=?", (project,))


@router.get("/projects")
def projects(request: Request, include_deleted: bool = False):
    with authorized(request) as (db, account):
        return [dict(row) for row in db.execute(
            """SELECT p.id,p.title,p.lifecycle,CASE WHEN p.owner=? THEN 'owner' ELSE m.role END AS role
               FROM projects p LEFT JOIN members m ON m.project=p.id AND m.account=?
               WHERE p.recovery_locked=0 AND (p.owner=? OR m.account IS NOT NULL)
               AND (p.lifecycle<>'deleted' OR (? AND p.owner=?)) ORDER BY p.created,p.id""",
            (account["id"], account["id"], account["id"], include_deleted, account["id"]),
        )]


@router.post("/projects", status_code=201)
def create_project(data: models.Project, request: Request):
    with authorized(request, write=True) as (db, account):
        project = add_project(db, account["id"], data.title, {"author": data.author})
    return {"id": project}


@router.get("/projects/{project}/members")
def members(project: models.Identifier, request: Request):
    with authorized(request) as (db, account):
        access = membership(db, project, account["id"], owner=True)
        successor = db.execute("SELECT account FROM project_successors WHERE project=?", (project,)).fetchone()
        return [{"id": row["id"], "name": row["name"], "email": row["email"], "role": row["role"],
                 "default_level": row["default_level"], "successor": bool(successor and successor["account"] == row["id"])}
                for row in db.execute(
                    """SELECT a.id,a.name,a.email,'owner' AS role,NULL AS default_level FROM accounts a WHERE a.id=?
                       UNION ALL SELECT a.id,a.name,a.email,m.role,m.default_level FROM accounts a JOIN members m
                       ON a.id=m.account WHERE m.project=?""", (access["owner"], project))]


@router.put("/projects/{project}/successor")
def set_successor(project: models.Identifier, data: models.Successor, request: Request):
    with authorized(request, write=True) as (db, account):
        member = membership(db, project, account["id"], owner=True, manage=True)
        if member["lifecycle"] == "deleted":
            error(404, "not_found")
        if data.account is None:
            db.execute("DELETE FROM project_successors WHERE project=?", (project,))
        else:
            if not db.execute(
                """SELECT 1 FROM members m JOIN accounts a ON a.id=m.account
                   WHERE m.project=? AND m.account=? AND a.verified=1 AND a.disabled=0 AND a.recovery_locked=0""",
                (project, data.account),
            ).fetchone():
                error(400, "successor_unavailable")
            db.execute("""INSERT INTO project_successors VALUES(?,?)
                          ON CONFLICT(project) DO UPDATE SET account=excluded.account""", (project, data.account))
    return {"status": "updated"}


@router.get("/projects/{project}/rights")
def rights(project: models.Identifier, request: Request):
    with authorized(request) as (db, account):
        membership(db, project, account["id"], owner=True)
        names = {value: key for key, value in LEVELS.items()}
        return [dict(row) | {"level": names[row["level"]]} for row in db.execute(
            "SELECT chapter,account,level FROM chapter_rights WHERE project=?", (project,))]


@router.patch("/projects/{project}/members/{member}")
def change_member(project: models.Identifier, member: models.Identifier, data: models.Member, request: Request):
    with authorized(request, write=True) as (db, account):
        membership(db, project, account["id"], owner=True)
        if not db.execute("UPDATE members SET role=? WHERE project=? AND account=?",
                          (data.role, project, member)).rowcount:
            error(404, "not_found")
        db.execute("UPDATE chapter_rights SET level=min(level,?) WHERE project=? AND account=?",
                   (ROLES[data.role], project, member))
        db.execute("UPDATE members SET default_level=min(default_level,?) WHERE project=? AND account=?",
                   (ROLES[data.role], project, member))
        db.execute("DELETE FROM presence WHERE project=? AND account=?", (project, member))
    return {"status": "updated"}


@router.delete("/projects/{project}/members/{member}")
def remove_member(project: models.Identifier, member: models.Identifier, request: Request):
    with authorized(request, write=True) as (db, account):
        row = membership(db, project, account["id"], owner=True, manage=True)
        if row["lifecycle"] == "deleted":
            error(404, "not_found")
        if not db.execute("DELETE FROM members WHERE project=? AND account=?", (project, member)).rowcount:
            error(404, "not_found")
        db.execute("INSERT OR IGNORE INTO removed_members VALUES(?,?)", (project, member))
        db.execute("""DELETE FROM registration_pending WHERE invite IN (
                   SELECT i.id FROM invites i JOIN accounts a ON i.email=a.email WHERE i.project=? AND a.id=?)""",
                   (project, member))
        db.execute("UPDATE invites SET revoked=1 WHERE project=? AND email=(SELECT email FROM accounts WHERE id=?)",
                   (project, member))
        db.execute("DELETE FROM presence WHERE project=? AND account=?", (project, member))
    return {"status": "removed"}


@router.put("/projects/{project}/chapters/{chapter}/rights/{member}")
def set_right(project: models.Identifier, chapter: models.Identifier, member: models.Identifier,
              data: models.Right, request: Request):
    with authorized(request, write=True) as (db, account):
        membership(db, project, account["id"], owner=True)
        chapter_access(db, project, chapter, account["id"])
        target = db.execute("SELECT role FROM members WHERE project=? AND account=?", (project, member)).fetchone()
        if not target:
            error(404, "not_found")
        if data.level is None:
            db.execute("DELETE FROM chapter_rights WHERE project=? AND chapter=? AND account=?", (project, chapter, member))
        else:
            level = LEVELS[data.level]
            if level > ROLES[target["role"]]:
                error(400, "role_ceiling")
            db.execute("INSERT INTO chapter_rights VALUES(?,?,?,?) ON CONFLICT DO UPDATE SET level=excluded.level",
                       (project, chapter, member, level))
        db.execute("DELETE FROM presence WHERE project=? AND chapter=? AND account=?", (project, chapter, member))
    return {"status": "updated"}


def add_invite(db, project, email, role, ttl_hours, uses, origin, default_level=None):
    token, identifier, expires = secret(), uid(), now() + ttl_hours * 3600
    db.execute("INSERT INTO invites(id,digest,project,email,role,expires,uses_left,default_level) VALUES(?,?,?,?,?,?,?,?)",
               (identifier, digest(token), project, email, role, expires, uses, default_level))
    return {"id": identifier, "expires": expires, "link": origin + "/account#invite=" + token}


@router.post("/projects/{project}/invites", status_code=201)
def invite(project: models.Identifier, data: models.Invite, request: Request, tasks: BackgroundTasks):
    email = str(data.email).casefold() if data.email else None
    if data.send_email or data.successor:
        if not email or data.successor and data.uses != 1:
            error(400, "invalid_invite_scope")
        with authorized(request) as (db, account):
            membership(db, project, account["id"], owner=True)
        if data.send_email:
            rate_limit(request, "invite-mail", account["id"], maximum=30)
    with authorized(request, write=True) as (db, account):
        project_row = membership(db, project, account["id"], owner=True)
        if data.successor and db.execute("SELECT 1 FROM project_successors WHERE project=?", (project,)).fetchone():
            error(409, "successor_exists")
        pending = db.execute("SELECT count(*) FROM invites WHERE project=? AND expires>? AND revoked=0",
                             (project, now())).fetchone()[0]
        if pending >= 100:
            error(429, "invitation_quota")
        ceiling = ROLES[data.role]
        if data.chapter_scope == "selected":
            if not data.chapters or data.initial_access not in (None, "none"):
                error(400, "invalid_invite_scope")
            check_dependencies(db, project, data.chapters)
        elif data.chapters or data.chapter_scope == "none" and data.initial_access not in (None, "none"):
            error(400, "invalid_invite_scope")
        default_level = (LEVELS[data.initial_access] if data.initial_access is not None else ceiling) if data.chapter_scope == "all" else 0
        if default_level > ceiling or any(LEVELS[level] > ceiling for level in data.chapters.values()):
            error(400, "role_ceiling")
        created = add_invite(db, project, email,
                             data.role, data.ttl_hours, data.uses, config(request).origin, default_level)
        if data.successor:
            db.execute("UPDATE invites SET successor=1 WHERE id=?", (created["id"],))
        db.executemany("INSERT INTO invite_chapters(invite,project,chapter,level) VALUES(?,?,?,?)",
                       ((created["id"], project, chapter, LEVELS[level]) for chapter, level in data.chapters.items()))
    if data.send_email and config(request).smtp_host and config(request).smtp_from:
        deliver(request, tasks, email, "invite", created["link"], (account["name"], account["email"], project_row["title"]))
        created["mail_queued"] = True
    return created


@router.get("/projects/{project}/invites")
def invites(project: models.Identifier, request: Request):
    with authorized(request) as (db, account):
        membership(db, project, account["id"], owner=True)
        items = [dict(row) for row in db.execute(
            """SELECT id,email,role,expires,uses_left,default_level,successor FROM invites
               WHERE project=? AND expires>? AND revoked=0 AND uses_left>0 ORDER BY expires""", (project, now()))]
        for item in items:
            item["chapters"] = {row["chapter"]: row["level"] for row in db.execute(
                "SELECT chapter,level FROM invite_chapters WHERE invite=?", (item["id"],))}
        return items


@router.delete("/projects/{project}/invites/{invitation}")
def revoke_invite(project: models.Identifier, invitation: models.Identifier, request: Request):
    with authorized(request, write=True) as (db, account):
        row = membership(db, project, account["id"], owner=True, manage=True)
        if row["lifecycle"] == "deleted":
            error(404, "not_found")
        if not db.execute("UPDATE invites SET revoked=1 WHERE project=? AND id=?", (project, invitation)).rowcount:
            error(404, "not_found")
        db.execute("DELETE FROM registration_pending WHERE invite=?", (invitation,))
    return {"status": "revoked"}


@router.post("/projects/{project}/invites/{invitation}/rotate")
def rotate_invite(project: models.Identifier, invitation: models.Identifier, request: Request):
    with authorized(request, write=True) as (db, account):
        membership(db, project, account["id"], owner=True)
        token = secret()
        row = db.execute(
            """UPDATE invites SET digest=? WHERE project=? AND id=? AND revoked=0
               AND expires>? AND uses_left>0 RETURNING expires""",
            (digest(token), project, invitation, now()),
        ).fetchone()
        if not row:
            error(404, "not_found")
        db.execute("DELETE FROM registration_pending WHERE invite=?", (invitation,))
        return {"id": invitation, "expires": row["expires"], "link": config(request).origin + "/account#invite=" + token}


@router.post("/invites/inspect")
def inspect_invitation(data: models.TokenInput, request: Request):
    rate_limit(request, "invite-inspect", per_peer=100)
    with transaction(config(request)) as db:
        row = db.execute(
            """SELECT i.email, p.title FROM invites i JOIN projects p ON p.id=i.project
               WHERE i.digest=? AND i.expires>? AND i.revoked=0 AND i.uses_left>0
               AND p.lifecycle='active' AND p.recovery_locked=0""", (digest(data.token), now()),
        ).fetchone()
        if not row:
            error(400, "invalid_or_expired_invitation")
        known = row["email"] and db.execute(
            "SELECT 1 FROM accounts WHERE email=? AND (verified=1 OR disabled=1 OR recovery_locked=1)",
            (row["email"],),
        ).fetchone()
        return {"email": row["email"], "title": row["title"], "registration_needed": bool(row["email"] and not known)}


@router.post("/invites/accept")
def accept(data: models.TokenInput, request: Request):
    rate_limit(request, "invite-accept", per_peer=100)
    with authorized(request, write=True) as (db, account):
        row = valid_invite(db, data.token, account["email"])
        project = row["project"]
        if not project:
            error(400, "registration_invite_only")
        owner = db.execute("SELECT owner FROM projects WHERE id=?", (project,)).fetchone()["owner"]
        if owner == account["id"] or db.execute("SELECT 1 FROM members WHERE project=? AND account=?",
                                                (project, account["id"])).fetchone():
            error(409, "already_member")
        if db.execute("SELECT count(*) FROM members WHERE project=?", (project,)).fetchone()[0] >= 100:
            error(429, "member_quota")
        removed = db.execute("SELECT 1 FROM removed_members WHERE project=? AND account=?",
                             (project, account["id"])).fetchone()
        if removed and not row["email"]:
            error(403, "personal_invitation_required")
        if row["successor"] and db.execute("SELECT 1 FROM project_successors WHERE project=?", (project,)).fetchone():
            error(409, "successor_exists")
        invite_capacity(db, row, account["email"])
        db.execute("INSERT INTO members VALUES(?,?,?,?)", (project, account["id"], row["role"], row["default_level"]))
        if row["successor"]:
            db.execute("INSERT INTO project_successors VALUES(?,?)", (project, account["id"]))
        db.execute(
            """INSERT INTO chapter_rights(project,chapter,account,level)
               SELECT ic.project,ic.chapter,?,ic.level FROM invite_chapters ic JOIN chapters c
               ON c.project=ic.project AND c.id=ic.chapter WHERE ic.invite=? AND c.deleted=0""",
            (account["id"], row["id"]),
        )
        db.execute("DELETE FROM registration_pending WHERE email=? AND invite=?", (account["email"], row["id"]))
        db.execute("DELETE FROM removed_members WHERE project=? AND account=?", (project, account["id"]))
        db.execute("UPDATE invites SET uses_left=uses_left-1 WHERE id=?", (row["id"],))
        return {"project": project, "role": row["role"]}


@router.post("/projects/{project}/chapters", status_code=201)
def create_chapter(project: models.Identifier, data: models.CreateChapter, request: Request):
    with authorized(request, write=True) as (db, account):
        membership(db, project, account["id"], owner=True)
        identifier, payload = str(data.id) if data.id else uid(), chapter_payload(data)
        current = db.execute("SELECT * FROM chapters WHERE project=? AND id=?", (project, identifier)).fetchone()
        if current:
            if not current["deleted"] and current["revision"] == 1 and unpack(current) == payload:
                return {"id": identifier, "revision": 1}
            error(409, "chapter_exists")
        count = db.execute("SELECT count(*) FROM chapters WHERE project=?", (project,)).fetchone()[0]
        if count >= 2000:
            error(429, "chapter_quota")
        quota(db, config(request), project, 2 * len(dump(payload).encode()))
        add_chapter(db, project, identifier, count, payload, account["id"])
        return {"id": identifier, "revision": 1}


@router.put("/projects/{project}/chapter-order")
def chapter_order(project: models.Identifier, data: models.ChapterOrder, request: Request):
    with authorized(request, write=True) as (db, account):
        member = membership(db, project, account["id"], owner=True)
        current = list(readable_chapters(db, project, account["id"], "owner"))
        if data.chapters == current:
            return {"revision": member["order_revision"]}
        if member["order_revision"] != data.base_revision:
            error(409, "chapter_order_conflict")
        if len(current) != len(data.chapters) or set(current) != set(data.chapters):
            error(400, "invalid_chapter_order")
        db.executemany("UPDATE chapters SET position=? WHERE project=? AND id=?",
                       ((position, project, identifier) for position, identifier in enumerate(data.chapters)))
        db.execute("UPDATE projects SET order_revision=order_revision+1 WHERE id=?", (project,))
    return {"revision": data.base_revision + 1}


@router.delete("/projects/{project}/chapters/{chapter}")
def remove_chapter(project: models.Identifier, chapter: models.Identifier, base_revision: int, request: Request):
    with authorized(request, write=True) as (db, account):
        membership(db, project, account["id"], owner=True)
        row = db.execute("SELECT revision,deleted FROM chapters WHERE project=? AND id=?", (project, chapter)).fetchone()
        if not row:
            error(404, "not_found")
        if row["deleted"]:
            return {"status": "removed"}
        if row["revision"] != base_revision:
            error(409, "revision_conflict")
        db.execute("UPDATE chapters SET deleted=1 WHERE project=? AND id=?", (project, chapter))
        db.execute("UPDATE projects SET order_revision=order_revision+1 WHERE id=?", (project,))
    return {"status": "removed"}


@router.get("/projects/{project}/chapters/{chapter}")
def read_chapter(project: models.Identifier, chapter: models.Identifier, request: Request):
    with authorized(request) as (db, account):
        row, _ = chapter_access(db, project, chapter, account["id"])
        return unpack(row) | {"id": chapter, "revision": row["revision"], "comments_revision": row["comments_revision"]}


def apply_edit(db, settings, project, chapter, account, row, base, operation, payload, fingerprint):
    replay = db.execute("SELECT * FROM mutations WHERE project=? AND chapter=? AND account=? AND key=?",
                        (project, chapter, account, operation)).fetchone()
    if replay:
        if replay["digest"] != fingerprint:
            error(409, "operation_reused")
        return JSONResponse(unpack(replay, "response"), status_code=replay["status"])
    if base > row["revision"]:
        error(409, "unknown_base_revision")
    if db.execute(
        "SELECT count(*) FROM mutations WHERE project=? AND created>?", (project, now() - 86400)
    ).fetchone()[0] >= 10000:
        error(429, "mutation_quota")
    encoded = dump(payload)
    if base != row["revision"]:
        if db.execute("SELECT count(*) FROM conflicts WHERE project=? AND chapter=? AND account=?",
                      (project, chapter, account)).fetchone()[0] >= 100:
            error(429, "conflict_quota")
        quota(db, settings, project, len(encoded.encode()))
        conflict = uid()
        db.execute("INSERT INTO conflicts VALUES(?,?,?,?,?,?,?)",
                   (conflict, project, chapter, account, base, encoded, now()))
        status, response = 409, {"code": "revision_conflict", "conflict": conflict, "revision": row["revision"]}
    else:
        revision = base + 1
        db.execute("DELETE FROM revisions WHERE project=? AND chapter=? AND revision<=?",
                   (project, chapter, revision - settings.history_limit))
        quota(db, settings, project, max(0, 2 * len(encoded.encode()) - len(row["payload"].encode())))
        db.execute("UPDATE chapters SET payload=?, title=?, revision=? WHERE project=? AND id=?",
                   (encoded, payload["title"], revision, project, chapter))
        db.execute("INSERT INTO revisions VALUES(?,?,?,?,?,?)", (project, chapter, revision, encoded, account, now()))
        status, response = 200, {"revision": revision}
    db.execute("INSERT INTO mutations VALUES(?,?,?,?,?,?,?,?)",
               (project, chapter, account, operation, fingerprint, status, dump(response), now()))
    return JSONResponse(response, status_code=status)


@router.put("/projects/{project}/chapters/{chapter}")
def edit_chapter(project: models.Identifier, chapter: models.Identifier, data: models.Edit, request: Request):
    with authorized(request, write=True) as (db, account):
        row, _ = chapter_access(db, project, chapter, account["id"], 3)
        return apply_edit(db, config(request), project, chapter, account["id"], row, data.base_revision,
                          str(data.operation), chapter_payload(data), digest(dump(data.model_dump(mode="json"))))


@router.get("/projects/{project}/chapters/{chapter}/history")
def history(project: models.Identifier, chapter: models.Identifier, request: Request, revision: int | None = None):
    with authorized(request) as (db, account):
        chapter_access(db, project, chapter, account["id"], 3)
        if revision is not None:
            row = db.execute("SELECT * FROM revisions WHERE project=? AND chapter=? AND revision=?",
                             (project, chapter, revision)).fetchone()
            if not row:
                error(404, "not_found")
            return unpack(row) | {"revision": row["revision"], "author": row["author"], "created": row["created"]}
        return [dict(row) for row in db.execute(
            "SELECT revision,author,created FROM revisions WHERE project=? AND chapter=? ORDER BY revision DESC",
            (project, chapter))]


@router.post("/projects/{project}/chapters/{chapter}/history/{revision}/restore")
def restore(project: models.Identifier, chapter: models.Identifier, revision: int, data: models.Restore, request: Request):
    with authorized(request, write=True) as (db, account):
        row, _ = chapter_access(db, project, chapter, account["id"], 3)
        fingerprint = digest(dump(["restore", revision, data.base_revision]))
        replay = db.execute("SELECT * FROM mutations WHERE project=? AND chapter=? AND account=? AND key=?",
                            (project, chapter, account["id"], str(data.operation))).fetchone()
        if replay:
            if replay["digest"] != fingerprint:
                error(409, "operation_reused")
            return JSONResponse(unpack(replay, "response"), status_code=replay["status"])
        previous = db.execute("SELECT payload FROM revisions WHERE project=? AND chapter=? AND revision=?",
                              (project, chapter, revision)).fetchone()
        if not previous:
            error(404, "not_found")
        return apply_edit(db, config(request), project, chapter, account["id"], row, data.base_revision,
                          str(data.operation), unpack(previous), fingerprint)


@router.get("/projects/{project}/chapters/{chapter}/conflicts")
def conflicts(project: models.Identifier, chapter: models.Identifier, request: Request, after: str = ""):
    with authorized(request) as (db, account):
        chapter_access(db, project, chapter, account["id"], 3)
        return [{"id": row["id"], "base_revision": row["base_revision"], "created": row["created"], **unpack(row)}
                for row in db.execute(
                    """SELECT * FROM conflicts WHERE project=? AND chapter=? AND account=? AND id>?
                       ORDER BY id LIMIT 20""", (project, chapter, account["id"], after))]


@router.delete("/projects/{project}/chapters/{chapter}/conflicts/{conflict}")
def discard_conflict(project: models.Identifier, chapter: models.Identifier, conflict: models.Identifier, request: Request):
    with authorized(request, write=True) as (db, account):
        chapter_access(db, project, chapter, account["id"], 3)
        if not db.execute("DELETE FROM conflicts WHERE project=? AND chapter=? AND account=? AND id=?",
                          (project, chapter, account["id"], conflict)).rowcount:
            error(404, "not_found")
    return {"status": "removed"}


@router.post("/projects/{project}/sync")
def sync(project: models.Identifier, data: models.Sync, request: Request, show_locked: bool = False):
    with authorized(request) as (db, account):
        member = membership(db, project, account["id"])
        server = identity(db)
        reset = (data.generation is not None or bool(data.known)) and data.generation != server["generation"]
        rows = readable_chapters(db, project, account["id"], member["role"])
        changed = []
        for position, (identifier, row) in enumerate(rows.items()):
            known = (0, 0) if reset else data.known.get(identifier, (0, 0))
            changed.append({"id": identifier, "position": position, "title": row["title"], "level": row["level"],
                            "revision": row["revision"], "comments_revision": row["comments_revision"],
                            "changed": list(known) != [row["revision"], row["comments_revision"]]})
        result = {"id": project, "title": member["title"], "role": member["role"], "chapters": changed,
                  "remove": sorted(data.known.keys() - rows.keys()), "server": server, "reset": reset,
                  "lifecycle": member["lifecycle"]}
        if show_locked:
            metadata = unpack(member, "metadata")
            result.update(author=metadata.get("author", ""), accent=metadata.get("accent", "forest"))
            ordered = db.execute("SELECT id FROM chapters WHERE project=? AND deleted=0 ORDER BY position,id", (project,))
            positions = {row["id"]: position for position, row in enumerate(ordered)}
            for entry in changed:
                entry["position"] = positions[entry["id"]]
            result["locked_positions"] = [position for identifier, position in positions.items() if identifier not in rows]
        if member["role"] == "owner":
            result["order_revision"] = member["order_revision"]
        return result


@router.get("/projects/{project}/search")
def search(project: models.Identifier, request: Request, q: str = Query(min_length=1, max_length=120)):
    with authorized(request) as (db, account):
        member = membership(db, project, account["id"])
        rows = readable_chapters(db, project, account["id"], member["role"])
        results = []
        query = q.casefold()
        for identifier, chapter in rows.items():
            row = db.execute("SELECT payload FROM chapters WHERE project=? AND id=?", (project, identifier)).fetchone()
            if query in chapter["title"].casefold() or query in search_text(unpack(row)["html"]).casefold():
                results.append({"id": identifier, "title": chapter["title"]})
            if len(results) >= 50:
                break
        return results


@router.post("/projects/{project}/chapters/{chapter}/presence")
def heartbeat(project: models.Identifier, chapter: models.Identifier, request: Request):
    with authorized(request, write=True) as (db, account):
        chapter_access(db, project, chapter, account["id"], 3)
        db.execute("INSERT INTO presence VALUES(?,?,?,?) ON CONFLICT DO UPDATE SET expires=excluded.expires",
                   (project, chapter, account["id"], now() + 60))
    return {"expires_in": 60}


@router.get("/projects/{project}/chapters/{chapter}/presence")
def presence(project: models.Identifier, chapter: models.Identifier, request: Request):
    with authorized(request) as (db, account):
        chapter_access(db, project, chapter, account["id"])
        return [dict(row) for row in db.execute(
            """SELECT a.id,a.name FROM presence p JOIN accounts a ON p.account=a.id
               WHERE p.project=? AND p.chapter=? AND p.expires>? AND a.disabled=0 AND a.recovery_locked=0""",
            (project, chapter, now()))]
