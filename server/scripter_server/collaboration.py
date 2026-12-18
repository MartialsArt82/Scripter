from fastapi import APIRouter, Request, Response

from . import models
from .documents import dump, quota, unpack
from .policy import chapter_access, membership, readable_chapters
from .projects import config
from .security import authorized, error, now

router = APIRouter(prefix="/v1")
COMMENT_LIMIT = 1000


def comment_json(row):
    return unpack(row) | {key: row[key] for key in ("id", "parent", "author", "author_name", "created", "updated", "revision")} | {
        "deleted": bool(row["deleted"])
    }


def insert_comment(db, project, chapter, identifier, parent, account, name, payload, timestamp):
    db.execute(
        """INSERT INTO comments(project,chapter,id,parent,author,author_name,payload,created,updated)
           VALUES(?,?,?,?,?,?,?,?,?)""",
        (project, chapter, identifier, parent, account, name, dump(payload), timestamp, timestamp),
    )


def bump_comments(db, project, chapter):
    db.execute("UPDATE chapters SET comments_revision=comments_revision+1 WHERE project=? AND id=?", (project, chapter))


@router.get("/projects/{project}/chapters/{chapter}/comments")
def read_comments(project: models.Identifier, chapter: models.Identifier, request: Request):
    with authorized(request) as (db, account):
        row, _ = chapter_access(db, project, chapter, account["id"])
        items = [comment_json(comment) for comment in db.execute(
            "SELECT * FROM comments WHERE project=? AND chapter=? ORDER BY created,rowid", (project, chapter))]
        return {"revision": row["comments_revision"], "comments": items}


@router.post("/projects/{project}/chapters/{chapter}/comments", status_code=201)
def add_comment(project: models.Identifier, chapter: models.Identifier, data: models.CommentCreate, request: Request):
    identifier, parent = str(data.id), str(data.parent) if data.parent else None
    payload = data.model_dump(exclude={"id", "parent"})
    if not payload["body"].strip():
        error(422, "empty_comment")
    with authorized(request, write=True) as (db, account):
        chapter_access(db, project, chapter, account["id"], 2)
        query = "SELECT * FROM comments WHERE project=? AND chapter=? AND id=?"
        current = db.execute(query, (project, chapter, identifier)).fetchone()
        if current:
            if current["author"] == account["id"] and current["parent"] == parent and unpack(current) == payload:
                return comment_json(current)
            error(409, "comment_exists")
        if parent:
            target = db.execute(query, (project, chapter, parent)).fetchone()
            if not target or target["parent"] or target["deleted"]:
                error(404, "not_found")
        if db.execute("SELECT count(*) FROM comments WHERE project=? AND chapter=?", (project, chapter)).fetchone()[0] >= COMMENT_LIMIT:
            error(429, "comment_quota")
        quota(db, config(request), project, len(dump(payload).encode()))
        insert_comment(db, project, chapter, identifier, parent, account["id"], account["name"], payload, now())
        bump_comments(db, project, chapter)
        return comment_json(db.execute(query, (project, chapter, identifier)).fetchone())


def comment_for_edit(db, project, chapter, identifier, account):
    _, member = chapter_access(db, project, chapter, account, 2)
    row = db.execute("SELECT * FROM comments WHERE project=? AND chapter=? AND id=?",
                     (project, chapter, identifier)).fetchone()
    if not row:
        error(404, "not_found")
    if row["author"] != account and member["role"] != "owner":
        error(403, "comment_permission")
    return row


@router.put("/projects/{project}/chapters/{chapter}/comments/{comment}")
def edit_comment(project: models.Identifier, chapter: models.Identifier, comment: models.Identifier,
                 data: models.CommentEdit, request: Request):
    payload = data.model_dump(exclude={"base_revision"})
    if not payload["body"].strip():
        error(422, "empty_comment")
    with authorized(request, write=True) as (db, account):
        row = comment_for_edit(db, project, chapter, comment, account["id"])
        if row["deleted"]:
            error(404, "not_found")
        if row["revision"] != data.base_revision:
            if row["revision"] == data.base_revision + 1 and unpack(row) == payload:
                return comment_json(row)
            error(409, "comment_revision_conflict")
        encoded = dump(payload)
        quota(db, config(request), project, max(0, len(encoded.encode()) - len(row["payload"].encode())))
        updated = db.execute(
            """UPDATE comments SET payload=?,updated=?,revision=revision+1
               WHERE project=? AND chapter=? AND id=? RETURNING *""", (encoded, now(), project, chapter, comment)).fetchone()
        bump_comments(db, project, chapter)
        return comment_json(updated)


@router.delete("/projects/{project}/chapters/{chapter}/comments/{comment}", status_code=204)
def delete_comment(project: models.Identifier, chapter: models.Identifier, comment: models.Identifier,
                   base_revision: int, request: Request):
    with authorized(request, write=True) as (db, account):
        row = comment_for_edit(db, project, chapter, comment, account["id"])
        if row["deleted"]:
            return Response(status_code=204)
        if row["revision"] != base_revision:
            error(409, "comment_revision_conflict")
        db.execute(
            "UPDATE comments SET deleted=1,payload='{}',updated=?,revision=revision+1 WHERE project=? AND chapter=? AND id=?",
            (now(), project, chapter, comment))
        bump_comments(db, project, chapter)
    return Response(status_code=204)


def board_view(db, project, visible, owner):
    notes = []
    for row in db.execute("SELECT payload FROM notes WHERE project=? ORDER BY id", (project,)):
        note = unpack(row)
        chapters = set(note["chapters"])
        if owner or (chapters and chapters <= visible.keys()):
            notes.append(note)
    identifiers = {note["id"] for note in notes}
    links = [unpack(row) for row in db.execute("SELECT * FROM note_links WHERE project=? ORDER BY id", (project,))
             if row["source"] in identifiers and row["target"] in identifiers]
    return {"notes": notes, "links": links}


@router.get("/projects/{project}/board")
def read_board(project: models.Identifier, request: Request):
    with authorized(request) as (db, account):
        member = membership(db, project, account["id"])
        owner = member["role"] == "owner"
        view = board_view(db, project, readable_chapters(db, project, account["id"], member["role"]), owner)
        if owner:
            view["revision"] = member["board_revision"]
        return view


def insert_board(db, project, notes, links, previous_notes=None):
    note_ids = {item.id for item in notes}
    if len(note_ids) != len(notes) or len({item.id for item in links}) != len(links):
        error(400, "duplicate_board_id")
    chapters = {row["id"]: row["deleted"] for row in db.execute(
        "SELECT id,deleted FROM chapters WHERE project=?", (project,))}
    for note in notes:
        dependencies = set(note.chapters)
        if dependencies - chapters.keys():
            error(400, "invalid_chapter_reference")
        previous = previous_notes.get(note.id, ()) if previous_notes is not None else ()
        retired = {chapter for chapter in previous if chapters.get(chapter)}
        if retired - dependencies:
            error(409, "board_deleted_reference")
        if any(chapters[chapter] and chapter not in retired for chapter in dependencies):
            error(400, "invalid_chapter_reference")
    for note in notes:
        db.execute("INSERT INTO notes VALUES(?,?,?)", (project, note.id, dump(note.model_dump())))
    for link in links:
        if link.source not in note_ids or link.to not in note_ids or link.source == link.to:
            error(400, "invalid_board_link")
        db.execute("INSERT INTO note_links VALUES(?,?,?,?,?)",
                   (project, link.id, link.source, link.to, dump(link.model_dump(by_alias=True))))


@router.put("/projects/{project}/board")
def write_board(project: models.Identifier, data: models.Board, request: Request):
    with authorized(request, write=True) as (db, account):
        member = membership(db, project, account["id"], owner=True)
        if member["board_revision"] != data.base_revision:
            error(409, "board_revision_conflict")
        previous_notes = {row["id"]: unpack(row)["chapters"] for row in db.execute(
            "SELECT id,payload FROM notes WHERE project=?", (project,))}
        db.execute("DELETE FROM notes WHERE project=?", (project,))
        insert_board(db, project, data.notes, data.links, previous_notes)
        quota(db, config(request), project, 0)
        db.execute("UPDATE projects SET board_revision=board_revision+1 WHERE id=?", (project,))
    return {"revision": data.base_revision + 1}
