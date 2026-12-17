import io
import json
import re
import stat
from hashlib import sha256
from pathlib import PurePosixPath
from zipfile import BadZipFile, ZIP_DEFLATED, ZIP_STORED, ZipFile

from fastapi import APIRouter, Header, Request, Response
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool

from . import models
from .collaboration import board_view, insert_board, insert_comment
from .documents import ID, chapter_payload, dump, image_matches, quota, unpack
from .policy import check_dependencies, membership, readable_chapters
from .projects import add_chapter, add_project, config
from .security import authorized, error, now, uid

router = APIRouter(prefix="/v1")
MIME = "application/vnd.scripter.project"
FILENAME = re.compile(ID.pattern + r"\.[a-z0-9]{1,14}")
BOOK_SETTINGS = {"font", "lang", "trim", "margins", "size", "leading", "pageNumbers"}
MEDIA = {"mp3", "m4a", "aac", "flac", "ogg", "opus", "wav", "mp4", "mov", "m4v", "webm", "mkv"}
OFFICE = {"docx", "odt", "epub", "doc", "rtf"}
TEXT = {"txt", "md", "markdown", "tex", "csv"}
IMAGES = {"png", "jpg", "jpeg", "gif", "webp", "avif", "bmp"}
KINDS = {"image", "pdf", "audio", "video", "text", "web", "file"}


def allowed_file(extension, content):
    if extension in IMAGES:
        return image_matches("jpeg" if extension == "jpg" else extension, content)
    if extension in TEXT:
        try:
            content.decode("utf-16" if content.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8")
        except UnicodeError:
            return False
        return b"\x00" not in content or content.startswith((b"\xff\xfe", b"\xfe\xff"))
    if extension == "pdf":
        return content.startswith(b"%PDF-")
    if extension in {"docx", "odt", "epub"}:
        return content.startswith(b"PK\x03\x04")
    if extension == "doc":
        return content.startswith(bytes.fromhex("D0CF11E0A1B11AE1"))
    if extension == "rtf":
        return content.startswith(b"{\\rtf")
    if extension in MEDIA:
        if extension == "wav":
            return content.startswith(b"RIFF") and content[8:12] == b"WAVE"
        if extension in {"flac", "ogg", "opus", "webm", "mkv"}:
            magic = {"flac": b"fLaC", "ogg": b"OggS", "opus": b"OggS",
                     "webm": b"\x1a\x45\xdf\xa3", "mkv": b"\x1a\x45\xdf\xa3"}
            return content.startswith(magic[extension])
        if extension in {"mp3", "aac"}:
            return content.startswith(b"ID3") or len(content) >= 2 and content[0] == 255 and content[1] & 0xE0 == 0xE0
        return content[4:8] in (b"ftyp", b"moov", b"mdat", b"wide")
    return False


def safe_label(value):
    return isinstance(value, str) and 0 < len(value) <= 255 and not re.search(r"[/\\\x00-\x1f\x7f]", value)


def checked_material(item, content):
    identifier, name = item["id"], item.get("name")
    if not ID.fullmatch(identifier) or not safe_label(name) or item.get("kind") not in KINDS:
        error(422, "invalid_material")
    filename = item.get("file")
    if filename is not None:
        if not FILENAME.fullmatch(filename) or not filename.startswith(identifier + ".") or content is None:
            error(422, "invalid_material")
        extension = filename.rsplit(".", 1)[-1]
        if extension == "bin":
            extension = PurePosixPath(name).suffix.lower().lstrip(".")
        if not allowed_file(extension, content):
            error(415, "unsupported_material")
    else:
        if content is not None or item["kind"] != "web" or not re.fullmatch(r"https?://[^\s\x00-\x1f]{1,2000}", item.get("url", "")):
            error(422, "invalid_material")
    payload = {key: item[key] for key in ("id", "name", "kind", "url", "file", "transcript") if key in item}
    if len(dump(payload).encode()) > 1024**2:
        error(413, "material_metadata_limit")
    return filename, payload


def material_view(db, project, visible, owner):
    scopes = {}
    for row in db.execute("SELECT material,chapter FROM material_chapters WHERE project=?", (project,)):
        scopes.setdefault(row["material"], set()).add(row["chapter"])
    result = []
    for row in db.execute("SELECT id,filename,payload FROM materials WHERE project=? ORDER BY id", (project,)):
        chapters = scopes.get(row["id"], set())
        if owner or (chapters and chapters <= visible.keys()):
            result.append(unpack(row) | {"chapters": sorted(chapters)})
    return result


@router.get("/projects/{project}/materials")
def list_materials(project: models.Identifier, request: Request):
    with authorized(request) as (db, account):
        member = membership(db, project, account["id"])
        return material_view(db, project, readable_chapters(db, project, account["id"], member["role"]),
                             member["role"] == "owner")


@router.get("/projects/{project}/materials/{material}")
def download_material(project: models.Identifier, material: models.Identifier, request: Request):
    with authorized(request) as (db, account):
        member = membership(db, project, account["id"])
        visible = readable_chapters(db, project, account["id"], member["role"])
        scopes = {row["chapter"] for row in db.execute(
            "SELECT chapter FROM material_chapters WHERE project=? AND material=?", (project, material))}
        if member["role"] != "owner" and (not scopes or not scopes <= visible.keys()):
            error(404, "not_found")
        row = db.execute("SELECT filename,content FROM materials WHERE project=? AND id=?",
                         (project, material)).fetchone()
        if not row or row["content"] is None:
            error(404, "not_found")
        return Response(row["content"], media_type="application/octet-stream",
                        headers={"Content-Disposition": f'attachment; filename="{row["filename"]}"'})


@router.put("/projects/{project}/materials/{material}", status_code=201)
async def upload_material(project: models.Identifier, material: models.Identifier, request: Request,
                          filename: str = Header(alias="X-Material-Name", max_length=255)):
    content = await request.body()
    return await run_in_threadpool(save_material, project, material, request, filename, content)


def save_material(project, material, request, filename, content):
    settings = config(request)
    with authorized(request, write=True) as (db, account):
        membership(db, project, account["id"], owner=True)
        if len(content) > settings.file_limit:
            error(413, "material_limit")
        if not safe_label(filename):
            error(422, "invalid_material")
        ext = PurePosixPath(filename).suffix.lower().lstrip(".")
        kind = "image" if ext in IMAGES else "pdf" if ext == "pdf" else "text" if ext in TEXT | OFFICE else "file"
        saved_name, payload = checked_material(
            {"id": material, "name": filename, "kind": kind, "file": material + "." + ext}, content)
        existing = db.execute("SELECT payload,content FROM materials WHERE project=? AND id=?", (project, material)).fetchone()
        if existing:
            if dump(payload) != existing["payload"] or content != existing["content"]:
                error(409, "material_exists")
            return payload
        if db.execute("SELECT count(*) FROM materials WHERE project=?", (project,)).fetchone()[0] >= 1000:
            error(429, "material_quota")
        quota(db, settings, project, len(content) + len(dump(payload).encode()))
        db.execute("INSERT INTO materials VALUES(?,?,?,?,?)", (project, material, saved_name, dump(payload), content))
        return payload


@router.put("/projects/{project}/materials/{material}/scope")
def scope_material(project: models.Identifier, material: models.Identifier, data: models.MaterialScope, request: Request):
    with authorized(request, write=True) as (db, account):
        membership(db, project, account["id"], owner=True)
        if not db.execute("SELECT 1 FROM materials WHERE project=? AND id=?", (project, material)).fetchone():
            error(404, "not_found")
        check_dependencies(db, project, data.chapters)
        db.execute("DELETE FROM material_chapters WHERE project=? AND material=?", (project, material))
        db.executemany("INSERT INTO material_chapters VALUES(?,?,?)",
                       ((project, material, chapter) for chapter in set(data.chapters)))
    return {"status": "updated"}


def parse_package(blob, settings):
    def unique_keys(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError("Duplicate JSON key")
        return result

    try:
        with ZipFile(io.BytesIO(blob)) as archive:
            entries, total = {}, 0
            if len(archive.infolist()) > 1002:
                error(413, "archive_entries")
            for entry in archive.infolist():
                name = entry.filename
                mode = stat.S_IFMT(entry.external_attr >> 16)
                if name in entries or entry.orig_filename != name or entry.flag_bits & 1:
                    error(422, "invalid_archive")
                if entry.compress_type not in (ZIP_DEFLATED, ZIP_STORED):
                    error(422, "invalid_archive")
                if name == "Material/":
                    if entry.file_size or mode not in (0, stat.S_IFDIR):
                        error(422, "invalid_archive")
                elif (name != "roman.json" and
                      not (name.startswith("Material/") and FILENAME.fullmatch(name[9:]))):
                    error(422, "invalid_archive_path")
                elif mode not in (0, stat.S_IFREG):
                    error(422, "invalid_archive")
                limit = min(settings.file_limit, 4 * 1024**2) if name == "roman.json" else settings.file_limit
                total += entry.file_size
                if entry.file_size > limit or total > settings.project_limit:
                    error(413, "archive_size")
                entries[name] = entry
            if "roman.json" not in entries:
                error(422, "invalid_archive")
            document = json.loads(archive.read("roman.json"), object_pairs_hook=unique_keys)
            if document["version"] != 1 or not 1 <= len(document["chapters"]) <= 2000 or len(document["assets"]) > 1000:
                error(422, "unsupported_project")
            media, expected, seen = [], set(), set()
            for item in document["assets"]:
                identifier = item["id"]
                if identifier in seen:
                    error(422, "duplicate_material_id")
                seen.add(identifier)
                filename = item.get("file")
                name = "Material/" + filename if filename else None
                if name and name not in entries:
                    error(422, "missing_material")
                content = archive.read(name) if name else None
                stored, payload = checked_material(item, content)
                media.append((identifier, stored, payload, content))
                if name:
                    expected.add(name)
            if set(entries) - {"roman.json", "Material/"} != expected:
                error(422, "unreferenced_material")
            return document, media
    except (BadZipFile, RuntimeError, TypeError, KeyError, ValueError, UnicodeError, RecursionError, AttributeError):
        error(422, "invalid_archive")


def import_project(db, settings, account, document, media):
    identifier = models.Project(title=document["title"], author=document.get("author", "") or "")
    saved_settings = document.get("settings", {})
    if not isinstance(saved_settings, dict):
        error(422, "invalid_archive")
    metadata = {key: document[key] for key in ("category", "accent", "speechRules", "active") if key in document}
    metadata.update(author=identifier.author, settings=saved_settings)
    project = add_project(db, account["id"], identifier.title, metadata)
    known = set()
    for position, chapter in enumerate(document["chapters"]):
        chapter_id = chapter["id"]
        if not ID.fullmatch(chapter_id) or chapter_id in known:
            error(422, "invalid_chapter_id")
        known.add(chapter_id)
        payload = models.Chapter(title=chapter["title"], html=chapter["html"],
                                 goal=chapter.get("goal") or 0, intent=chapter.get("intent") or "")
        add_chapter(db, project, chapter_id, position, chapter_payload(payload), account["id"])
        comment_ids = set()
        for item in chapter.get("comments", []):
            comment_id = item["id"]
            if not ID.fullmatch(comment_id) or comment_id in comment_ids:
                error(422, "invalid_comment_id")
            comment_ids.add(comment_id)
            value = models.Comment.model_validate({key: item[key] for key in ("body", "quote", "color", "resolved") if key in item})
            insert_comment(db, project, chapter_id, comment_id, None, account["id"], account["name"], value.model_dump(), now())
            for reply in item.get("replies", []):
                reply_value = models.Comment(body=reply).model_dump()
                insert_comment(db, project, chapter_id, uid(), comment_id, account["id"], account["name"], reply_value, now())
        if comment_ids:
            db.execute("UPDATE chapters SET comments_revision=1 WHERE project=? AND id=?", (project, chapter_id))
    notes = [models.Note.model_validate(item) for item in document.get("storyboard", [])]
    links = [models.Link.model_validate(item) for item in document.get("storyLinks", [])]
    if len(notes) > 500 or len(links) > 1500:
        error(413, "board_limit")
    insert_board(db, project, notes, links)
    for identifier, filename, payload, content in media:
        db.execute("INSERT INTO materials VALUES(?,?,?,?,?)", (project, identifier, filename, dump(payload), content))
    quota(db, settings, project, 0)
    return project


@router.post("/projects/import", status_code=201)
async def upload_scrpt(request: Request, operation: models.Identifier = Header(alias="Idempotency-Key")):
    blob = await request.body()
    return await run_in_threadpool(save_scrpt, request, operation, blob)


def save_scrpt(request, operation, blob):
    with authorized(request):
        pass
    fingerprint = sha256(blob).hexdigest()
    settings = config(request)
    with authorized(request) as (db, account):
        row = db.execute("SELECT * FROM imports WHERE account=? AND operation=?", (account["id"], operation)).fetchone()
        if row:
            if row["digest"] != fingerprint:
                error(409, "operation_reused")
            return {"id": row["project"]}
    document, media = parse_package(blob, settings)
    with authorized(request, write=True) as (db, account):
        row = db.execute("SELECT * FROM imports WHERE account=? AND operation=?", (account["id"], operation)).fetchone()
        if row:
            if row["digest"] != fingerprint:
                error(409, "operation_reused")
            return {"id": row["project"]}
        try:
            project = import_project(db, settings, account, document, media)
        except (ValidationError, TypeError, KeyError, ValueError, AttributeError, RecursionError):
            error(422, "invalid_project")
        db.execute("INSERT INTO imports VALUES(?,?,?,?)", (account["id"], operation, fingerprint, project))
        return {"id": project}


def legacy_comments(db, project, chapter):
    rows = db.execute(
        """SELECT * FROM comments WHERE project=? AND chapter=?
           ORDER BY created,rowid""", (project, chapter)).fetchall()
    replies = {}
    for row in rows:
        if row["parent"] and not row["deleted"]:
            replies.setdefault(row["parent"], []).append(unpack(row)["body"])
    result = []
    for row in rows:
        if row["parent"]:
            continue
        if row["deleted"]:
            if not replies.get(row["id"]):
                continue
            payload = {"body": "[Kommentar gelöscht]", "resolved": True, "color": "yellow", "quote": ""}
        else:
            payload = unpack(row)
        result.append(payload | {"id": row["id"], "replies": replies.get(row["id"], [])})
    return result


@router.get("/projects/{project}/export.scrpt")
def export_scrpt(project: models.Identifier, request: Request):
    with authorized(request) as (db, account):
        member = membership(db, project, account["id"])
        owner = member["role"] == "owner"
        visible = readable_chapters(db, project, account["id"], member["role"])
        if not visible:
            error(409, "no_visible_chapters")
        metadata = unpack(member, "metadata")
        chapters = []
        for identifier in visible:
            row = db.execute("SELECT payload FROM chapters WHERE project=? AND id=?", (project, identifier)).fetchone()
            payload = unpack(row) | {"id": identifier}
            comments = legacy_comments(db, project, identifier)
            if comments:
                payload["comments"] = comments
            chapters.append(payload)
        materials = material_view(db, project, visible, owner)
        board = board_view(db, project, visible, owner)
        preferences = metadata.get("settings", {})
        snapshot = {
            "version": 1, "title": member["title"], "author": metadata.get("author", ""),
            "category": metadata.get("category", "general"), "accent": metadata.get("accent", "forest"),
            "active": metadata.get("active") if metadata.get("active") in visible else chapters[0]["id"],
            "chapters": chapters, "assets": [{k: v for k, v in item.items() if k != "chapters"} for item in materials],
            "storyboard": board["notes"], "storyLinks": board["links"],
            "speechRules": metadata.get("speechRules", []) if owner else [],
            "settings": preferences if owner else {key: value for key, value in preferences.items() if key in BOOK_SETTINGS},
        }
        buffer = io.BytesIO()
        with ZipFile(buffer, "w", ZIP_DEFLATED, compresslevel=1) as archive:
            archive.writestr("roman.json", dump(snapshot))
            archive.writestr("Material/", b"")
            for item in materials:
                if item.get("file"):
                    row = db.execute("SELECT content FROM materials WHERE project=? AND id=?",
                                     (project, item["id"])).fetchone()
                    archive.writestr("Material/" + item["file"], row["content"])
        return Response(buffer.getvalue(), media_type=MIME,
                        headers={"Content-Disposition": f'attachment; filename="{project}.scrpt"'})
