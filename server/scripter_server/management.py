from fastapi import APIRouter, Request

from . import models
from .documents import dump, quota, unpack
from .policy import LEVELS, ROLES, membership
from .security import authorized, error, now

router = APIRouter(prefix="/v1")


@router.get("/projects/{project}")
def project_details(project: models.Identifier, request: Request):
    with authorized(request) as (db, account):
        row = membership(db, project, account["id"], manage=True)
        meta = unpack(row, "metadata")
        return {
            "id": project, "title": row["title"], "role": row["role"], "lifecycle": row["lifecycle"],
            "revision": row["settings_revision"], "author": meta.get("author", ""),
            "category": meta.get("category", "general"), "accent": meta.get("accent", "forest"),
            "book": {key: value for key, value in meta.get("settings", {}).items()
                     if key in models.BookSettings.model_fields},
        }


def require_revision(row, revision):
    if row["settings_revision"] != revision:
        error(409, "project_revision_conflict")


@router.patch("/projects/{project}")
def change_settings(project: models.Identifier, data: models.ProjectSettings, request: Request):
    with authorized(request, write=True) as (db, account):
        row = membership(db, project, account["id"], owner=True)
        require_revision(row, data.base_revision)
        changed = data.model_dump(exclude_none=True, exclude={"base_revision"})
        meta = unpack(row, "metadata")
        title = changed.pop("title", row["title"])
        book = changed.pop("book", None)
        meta.update(changed)
        if book is not None:
            meta["settings"] = meta.get("settings", {}) | book
        encoded = dump(meta)
        quota(db, request.app.state.settings, project, len(encoded.encode()) - len(row["metadata"].encode()))
        db.execute("UPDATE projects SET title=?,metadata=?,settings_revision=settings_revision+1 WHERE id=?",
                   (title, encoded, project))
    return {"revision": data.base_revision + 1}


@router.put("/projects/{project}/archive")
def archive_project(project: models.Identifier, data: models.ProjectArchive, request: Request):
    with authorized(request, write=True) as (db, account):
        row = membership(db, project, account["id"], owner=True, manage=True)
        require_revision(row, data.base_revision)
        if row["lifecycle"] == "deleted":
            error(409, "project_deleted")
        lifecycle = "archived" if data.archived else "active"
        db.execute("UPDATE projects SET lifecycle=?,settings_revision=settings_revision+1 WHERE id=?", (lifecycle, project))
        if data.archived:
            db.execute("DELETE FROM presence WHERE project=?", (project,))
    return {"revision": data.base_revision + 1, "lifecycle": lifecycle}


def change_deleted_project(project, data, request, before, after):
    with authorized(request, write=True) as (db, account):
        row = membership(db, project, account["id"], owner=True, manage=True)
        require_revision(row, data.base_revision)
        if row["lifecycle"] != before or data.confirm_title != row["title"]:
            error(409, "project_confirmation_required")
        db.execute("UPDATE projects SET lifecycle=?,settings_revision=settings_revision+1 WHERE id=?", (after, project))
        if after == "deleted":
            db.execute("DELETE FROM registration_pending WHERE invite IN (SELECT id FROM invites WHERE project=?)", (project,))
            db.execute("UPDATE invites SET revoked=1 WHERE project=?", (project,))
    return {"revision": data.base_revision + 1, "lifecycle": after}


@router.delete("/projects/{project}")
def delete_project(project: models.Identifier, data: models.ProjectConfirm, request: Request):
    return change_deleted_project(project, data, request, "archived", "deleted")


@router.post("/projects/{project}/restore")
def restore_project(project: models.Identifier, data: models.ProjectConfirm, request: Request):
    return change_deleted_project(project, data, request, "deleted", "archived")


@router.get("/projects/{project}/deleted-chapters")
def deleted_chapters(project: models.Identifier, request: Request):
    with authorized(request) as (db, account):
        membership(db, project, account["id"], owner=True)
        return [dict(row) for row in db.execute(
            "SELECT id,title,revision FROM chapters WHERE project=? AND deleted=1 ORDER BY position,id", (project,))]


@router.post("/projects/{project}/chapters/{chapter}/restore")
def restore_chapter(project: models.Identifier, chapter: models.Identifier, data: models.Restore, request: Request):
    with authorized(request, write=True) as (db, account):
        membership(db, project, account["id"], owner=True)
        row = db.execute("SELECT payload,revision,deleted,position FROM chapters WHERE project=? AND id=?",
                         (project, chapter)).fetchone()
        if not row:
            error(404, "not_found")
        replay = db.execute("SELECT digest,response FROM mutations WHERE project=? AND chapter=? AND account=? AND key=?",
                            (project, chapter, account["id"], str(data.operation))).fetchone()
        fingerprint = "undelete:" + str(data.base_revision)
        if replay:
            if replay["digest"] != fingerprint:
                error(409, "operation_reused")
            return unpack(replay, "response")
        if not row["deleted"] or row["revision"] != data.base_revision:
            error(409, "revision_conflict")
        revision = row["revision"] + 1
        settings = request.app.state.settings
        db.execute("DELETE FROM revisions WHERE project=? AND chapter=? AND revision<=?",
                   (project, chapter, revision - settings.history_limit))
        quota(db, settings, project, len(row["payload"].encode()))
        ordered = [item["id"] for item in db.execute(
            "SELECT id FROM chapters WHERE project=? AND deleted=0 ORDER BY position,id", (project,))]
        ordered.insert(row["position"], chapter)
        db.execute("UPDATE chapters SET deleted=0,revision=? WHERE project=? AND id=?", (revision, project, chapter))
        db.executemany("UPDATE chapters SET position=? WHERE project=? AND id=?",
                       ((position, project, identifier) for position, identifier in enumerate(ordered)))
        db.execute("UPDATE projects SET order_revision=order_revision+1 WHERE id=?", (project,))
        db.execute("INSERT INTO revisions VALUES(?,?,?,?,?,?)",
                   (project, chapter, revision, row["payload"], account["id"], now()))
        result = {"id": chapter, "revision": revision}
        db.execute("INSERT INTO mutations VALUES(?,?,?,?,?,?,?,?)",
                   (project, chapter, account["id"], str(data.operation), fingerprint, 200, dump(result), now()))
        return result


@router.put("/projects/{project}/members/{member}/default-right")
def member_default(project: models.Identifier, member: models.Identifier, data: models.ChapterGrant, request: Request):
    with authorized(request, write=True) as (db, account):
        row = membership(db, project, account["id"], owner=True, manage=True)
        target = db.execute("SELECT role,default_level FROM members WHERE project=? AND account=?", (project, member)).fetchone()
        if not target:
            error(404, "not_found")
        ceiling = ROLES[target["role"]]
        level = ceiling if data.level is None else LEVELS[data.level]
        if level > ceiling:
            error(400, "role_ceiling")
        current = ceiling if target["default_level"] is None else target["default_level"]
        if row["lifecycle"] != "active" and level > current:
            error(409, "project_read_only")
        db.execute("UPDATE members SET default_level=? WHERE project=? AND account=?", (level, project, member))
        db.execute("DELETE FROM presence WHERE project=? AND account=?", (project, member))
    return {"default_level": level}
