import asyncio
import json
import re
import stat
from contextlib import asynccontextmanager
from hashlib import sha256
from math import isfinite
from pathlib import PurePosixPath
from shutil import copyfileobj
from struct import unpack as unpack_zip
from tempfile import TemporaryFile
from zipfile import BadZipFile, ZIP_DEFLATED, ZIP_STORED, ZipFile
from zlib import error as ZlibError

from fastapi import APIRouter, Header, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import ValidationError
from starlette.requests import ClientDisconnect
from starlette.concurrency import run_in_threadpool

from . import models
from .collaboration import COMMENT_LIMIT, board_view, insert_board, insert_comment
from .documents import ID, chapter_payload, dump, image_matches, quota, unpack
from .policy import check_dependencies, membership, readable_chapters
from .projects import add_chapter, add_project, config
from .security import authorized, error, now, require_generation, uid

router = APIRouter(prefix="/v1")
MIME = "application/vnd.scripter.project"
FILENAME = re.compile(ID.pattern + r"\.[a-z0-9]{1,14}")
MEDIA = {"mp3", "m4a", "aac", "flac", "ogg", "opus", "wav", "mp4", "mov", "m4v", "webm", "mkv"}
OFFICE = {"docx", "odt", "epub", "doc", "rtf"}
TEXT = {"txt", "md", "markdown", "tex", "csv"}
IMAGES = {"png", "jpg", "jpeg", "gif", "webp", "avif", "bmp"}
KINDS = {"image", "pdf", "audio", "video", "text", "web", "file"}
MAX_ZIP_ENTRIES = 1002
MAX_DIRECTORY_BYTES = 512 * 1024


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
    for row in db.execute(
        "SELECT id,filename,payload,revision FROM materials WHERE project=? AND deleted=0 ORDER BY id", (project,),
    ):
        chapters = scopes.get(row["id"], set())
        if owner or (chapters and chapters <= visible.keys()):
            yield unpack(row) | {"chapters": sorted(chapters), "revision": row["revision"]}


@asynccontextmanager
async def spooled_upload(request, limit):
    length, fingerprint = 0, sha256()
    with TemporaryFile(dir=config(request).spool) as stream:
        try:
            async with asyncio.timeout(90):
                async for chunk in request.stream():
                    length += len(chunk)
                    if length > limit:
                        error(413, "request_limit")
                    fingerprint.update(chunk)
                    if chunk:
                        await run_in_threadpool(stream.write, chunk)
        except TimeoutError:
            error(408, "request_timeout")
        except ClientDisconnect:
            error(400, "upload_disconnected")
        stream.seek(0)
        yield stream, fingerprint.hexdigest()


@router.get("/projects/{project}/materials")
def list_materials(project: models.Identifier, request: Request):
    with authorized(request) as (db, account):
        member = membership(db, project, account["id"])
        return list(material_view(db, project, readable_chapters(db, project, account["id"], member["role"]),
                                  member["role"] == "owner"))


@router.get("/projects/{project}/materials/{material}")
def download_material(project: models.Identifier, material: models.Identifier, request: Request):
    with authorized(request) as (db, account):
        member = membership(db, project, account["id"])
        visible = readable_chapters(db, project, account["id"], member["role"])
        scopes = {row["chapter"] for row in db.execute(
            "SELECT chapter FROM material_chapters WHERE project=? AND material=?", (project, material))}
        if member["role"] != "owner" and (not scopes or not scopes <= visible.keys()):
            error(404, "not_found")
        row = db.execute("SELECT filename,content FROM materials WHERE project=? AND id=? AND deleted=0",
                         (project, material)).fetchone()
        if not row or row["content"] is None:
            error(404, "not_found")
        return Response(row["content"], media_type="application/octet-stream",
                        headers={"Content-Disposition": f'attachment; filename="{row["filename"]}"'})


@router.put("/projects/{project}/materials/{material}", status_code=201)
async def upload_material(project: models.Identifier, material: models.Identifier, request: Request,
                          filename: str = Header(alias="X-Material-Name", max_length=255),
                          base_revision: int | None = None):
    await run_in_threadpool(check_upload_access, request, project)
    async with spooled_upload(request, config(request).file_limit) as (stream, _):
        return await run_in_threadpool(save_material, project, material, request, filename, stream, base_revision)


def check_upload_access(request, project=None):
    with authorized(request) as (db, account):
        require_generation(request, db)
        if project is not None:
            row = membership(db, project, account["id"], owner=True)
            if row["lifecycle"] != "active":
                error(409, "project_read_only")


def save_material(project, material, request, filename, stream, base_revision):
    settings = config(request)
    content = stream.read(settings.file_limit + 1)
    if len(content) > settings.file_limit:
        error(413, "material_limit")
    with authorized(request, write=True) as (db, account):
        membership(db, project, account["id"], owner=True)
        if not safe_label(filename):
            error(422, "invalid_material")
        ext = PurePosixPath(filename).suffix.lower().lstrip(".")
        kind = "image" if ext in IMAGES else "pdf" if ext == "pdf" else "text" if ext in TEXT | OFFICE else "file"
        saved_name, payload = checked_material(
            {"id": material, "name": filename, "kind": kind, "file": material + "." + ext}, content)
        existing = db.execute("SELECT payload,content,revision,deleted FROM materials WHERE project=? AND id=?",
                              (project, material)).fetchone()
        encoded = dump(payload)
        if existing:
            if (not existing["deleted"] and existing["payload"] == encoded and existing["content"] == content
                    and (base_revision is None or base_revision + 1 == existing["revision"])):
                return payload | {"revision": existing["revision"]}
            if base_revision != existing["revision"] or existing["deleted"]:
                error(409, "material_revision_conflict")
            quota(db, settings, project, len(content) + len(encoded.encode()))
            db.execute(
                """INSERT INTO material_history
                   SELECT project,id,revision,filename,payload,content FROM materials WHERE project=? AND id=?""",
                (project, material),
            )
            revision = existing["revision"] + 1
            db.execute("UPDATE materials SET filename=?,payload=?,content=?,revision=? WHERE project=? AND id=?",
                       (saved_name, encoded, content, revision, project, material))
            return payload | {"revision": revision}
        if base_revision is not None:
            error(404, "not_found")
        if db.execute("SELECT count(*) FROM materials WHERE project=?", (project,)).fetchone()[0] >= 1000:
            error(429, "material_quota")
        quota(db, settings, project, len(content) + len(encoded.encode()))
        db.execute("INSERT INTO materials(project,id,filename,payload,content) VALUES(?,?,?,?,?)",
                   (project, material, saved_name, encoded, content))
        return payload | {"revision": 1}


@router.delete("/projects/{project}/materials/{material}", status_code=204)
def delete_material(project: models.Identifier, material: models.Identifier, base_revision: int, request: Request):
    with authorized(request, write=True) as (db, account):
        membership(db, project, account["id"], owner=True)
        row = db.execute("SELECT revision,deleted FROM materials WHERE project=? AND id=?", (project, material)).fetchone()
        if not row:
            error(404, "not_found")
        if not row["deleted"]:
            if row["revision"] != base_revision:
                error(409, "material_revision_conflict")
            db.execute("UPDATE materials SET deleted=1,revision=revision+1 WHERE project=? AND id=?", (project, material))
    return Response(status_code=204)


@router.get("/projects/{project}/materials/{material}/revisions")
def material_revisions(project: models.Identifier, material: models.Identifier, request: Request):
    with authorized(request) as (db, account):
        membership(db, project, account["id"], owner=True)
        current = db.execute("SELECT revision,deleted,payload FROM materials WHERE project=? AND id=?",
                             (project, material)).fetchone()
        if not current:
            error(404, "not_found")
        return {"current": unpack(current) | {"revision": current["revision"], "deleted": bool(current["deleted"]),
                                             "content_revision": current["revision"] - current["deleted"]},
                "previous": [unpack(row) | {"revision": row["revision"]} for row in db.execute(
                    "SELECT revision,payload FROM material_history WHERE project=? AND material=? ORDER BY revision DESC",
                    (project, material))]}


@router.get("/projects/{project}/materials/{material}/revisions/{revision}")
def download_material_revision(project: models.Identifier, material: models.Identifier, revision: int, request: Request):
    with authorized(request) as (db, account):
        membership(db, project, account["id"], owner=True)
        row = db.execute(
            """SELECT filename,content FROM material_history WHERE project=? AND material=? AND revision=?
               UNION ALL SELECT filename,content FROM materials WHERE project=? AND id=? AND revision-deleted=?""",
            (project, material, revision, project, material, revision),
        ).fetchone()
        if not row or row["content"] is None:
            error(404, "not_found")
        return Response(row["content"], media_type="application/octet-stream",
                        headers={"Content-Disposition": f'attachment; filename="{row["filename"]}"'})


@router.put("/projects/{project}/materials/{material}/scope")
def scope_material(project: models.Identifier, material: models.Identifier, data: models.MaterialScope, request: Request):
    with authorized(request, write=True) as (db, account):
        membership(db, project, account["id"], owner=True)
        if not db.execute("SELECT 1 FROM materials WHERE project=? AND id=? AND deleted=0", (project, material)).fetchone():
            error(404, "not_found")
        check_dependencies(db, project, data.chapters)
        db.execute("DELETE FROM material_chapters WHERE project=? AND material=?", (project, material))
        db.executemany("INSERT INTO material_chapters VALUES(?,?,?)",
                       ((project, material, chapter) for chapter in set(data.chapters)))
    return {"status": "updated"}


def parse_package(archive, settings):
    def unique_keys(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError("Duplicate JSON key")
        return result

    def finite_number(value):
        parsed = float(value)
        if not isfinite(parsed):
            raise ValueError("Non-finite JSON number")
        return parsed

    try:
        entries, total = {}, 0
        if len(archive.infolist()) > MAX_ZIP_ENTRIES:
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
            limit = settings.manifest_limit if name == "roman.json" else settings.file_limit
            total += entry.file_size
            if entry.file_size > limit or total > settings.project_limit:
                error(413, "archive_size")
            entries[name] = entry
        if "roman.json" not in entries:
            error(422, "invalid_archive")
        document = json.loads(archive.read("roman.json"), object_pairs_hook=unique_keys,
                              parse_constant=finite_number, parse_float=finite_number)
        if document["version"] != 1 or not archive_list(document, "chapters", 2000):
            error(422, "unsupported_project")
        media, expected, seen = [], set(), set()
        for item in archive_list(document, "assets", 1000):
            identifier = item["id"]
            if identifier in seen:
                error(422, "duplicate_material_id")
            seen.add(identifier)
            filename = item.get("file")
            name = "Material/" + filename if filename else None
            if name and name not in entries:
                error(422, "missing_material")
            media.append((item, name))
            if name:
                expected.add(name)
        if set(entries) - {"roman.json", "Material/"} != expected:
            error(422, "unreferenced_material")
        return document, media
    except (BadZipFile, ZlibError, RuntimeError, TypeError, KeyError, ValueError, UnicodeError, RecursionError, AttributeError):
        error(422, "invalid_archive")


def archive_list(document, key, limit, required=True):
    items = document[key] if required else document.get(key, [])
    if not isinstance(items, list):
        error(422, "invalid_archive")
    if len(items) > limit:
        error(413, "archive_collection_limit")
    return items


def import_project(db, settings, account, document, media, archive):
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
        comments = archive_list(chapter, "comments", COMMENT_LIMIT, required=False)
        remaining_replies = COMMENT_LIMIT - len(comments)
        for item in comments:
            comment_id = item["id"]
            if not ID.fullmatch(comment_id) or comment_id in comment_ids:
                error(422, "invalid_comment_id")
            comment_ids.add(comment_id)
            value = models.Comment.model_validate({key: item[key] for key in ("body", "quote", "color", "resolved") if key in item})
            insert_comment(db, project, chapter_id, comment_id, None, account["id"], account["name"], value.model_dump(), now())
            replies = archive_list(item, "replies", remaining_replies, required=False)
            remaining_replies -= len(replies)
            for reply in replies:
                reply_value = models.Comment(body=reply).model_dump()
                insert_comment(db, project, chapter_id, uid(), comment_id, account["id"], account["name"], reply_value, now())
        if comment_ids:
            db.execute("UPDATE chapters SET comments_revision=1 WHERE project=? AND id=?", (project, chapter_id))
    notes = [models.Note.model_validate(item) for item in archive_list(document, "storyboard", 500, required=False)]
    links = [models.Link.model_validate(item) for item in archive_list(document, "storyLinks", 1500, required=False)]
    insert_board(db, project, notes, links)
    for item, name in media:
        content = archive.read(name) if name else None
        filename, payload = checked_material(item, content)
        db.execute("INSERT INTO materials(project,id,filename,payload,content) VALUES(?,?,?,?,?)",
                   (project, item["id"], filename, dump(payload), content))
        del content
    quota(db, settings, project, 0)
    return project


@router.post("/projects/import", status_code=201)
async def upload_scrpt(request: Request, operation: models.Identifier = Header(alias="Idempotency-Key")):
    await run_in_threadpool(check_upload_access, request)
    async with spooled_upload(request, config(request).archive_limit) as (stream, digest):
        return await run_in_threadpool(save_scrpt, request, operation, stream, digest)


def save_scrpt(request, operation, stream, fingerprint):
    settings = config(request)
    try:
        validate_directory(stream)
        with ZipFile(stream) as archive, authorized(request, write=True) as (db, account):
            row = db.execute("SELECT * FROM imports WHERE account=? AND operation=?",
                             (account["id"], operation)).fetchone()
            if row:
                if row["digest"] != fingerprint:
                    error(409, "operation_reused")
                membership(db, row["project"], account["id"], owner=True)
                return {"id": row["project"]}
            document, media = parse_package(archive, settings)
            project = import_project(db, settings, account, document, media, archive)
            db.execute("INSERT INTO imports VALUES(?,?,?,?)", (account["id"], operation, fingerprint, project))
            return {"id": project}
    except (BadZipFile, ZlibError, ValidationError, TypeError, KeyError, ValueError, AttributeError, RecursionError, RuntimeError):
        error(422, "invalid_project")


def validate_directory(stream):
    # ZipFile loads the whole central directory at construction time. Bound it first.
    size = stream.seek(0, 2)
    start = max(0, size - 65557)
    stream.seek(start)
    end = stream.read()
    offset = end.rfind(b"PK\x05\x06")
    if offset < 0 or len(end) - offset < 22:
        error(422, "invalid_archive")
    disk, directory_disk, local, entries, length, position, comment = unpack_zip("<4H2LH", end[offset + 4:offset + 22])
    if (disk or directory_disk or local != entries or len(end) != offset + 22 + comment
            or position + length != start + offset):
        error(422, "invalid_archive")
    if entries > MAX_ZIP_ENTRIES or length > MAX_DIRECTORY_BYTES:
        error(413, "archive_entries")
    stream.seek(0)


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


def export_chapters(db, project, visible):
    for identifier in visible:
        row = db.execute("SELECT payload FROM chapters WHERE project=? AND id=?", (project, identifier)).fetchone()
        payload = unpack(row) | {"id": identifier}
        comments = legacy_comments(db, project, identifier)
        if comments:
            payload["comments"] = comments
        yield payload


def projected_chapter_size(chapter):
    if len(chapter["html"]) > models.CHAPTER_HTML_LIMIT:
        error(413, "chapter_html_limit")
    payload = models.Chapter.model_validate({key: value for key, value in chapter.items() if key not in {"id", "comments"}})
    total = 2 * len(dump(chapter_payload(payload)).encode())
    comments = chapter.get("comments", [])
    if len(comments) + sum(len(item["replies"]) for item in comments) > COMMENT_LIMIT:
        error(413, "archive_collection_limit")
    for item in comments:
        comment = models.Comment.model_validate({key: item[key] for key in ("body", "quote", "color", "resolved")})
        total += len(dump(comment.model_dump()).encode())
        for reply in item["replies"]:
            total += len(dump(models.Comment(body=reply).model_dump()).encode())
    return total


def zipped_export(buffer, db, project, member, visible, settings):
    owner = member["role"] == "owner"
    metadata = unpack(member, "metadata")
    board = board_view(db, project, visible, owner)
    if owner:
        # A note that depended on a deleted chapter becomes owner-only on import.
        # Keeping the other bindings would turn a private note into a shared one.
        for note in board["notes"]:
            if set(note["chapters"]) - visible.keys():
                note["chapters"] = []
    preferences = metadata.get("settings", {})
    active = metadata.get("active")
    snapshot = {
        "version": 1, "title": member["title"], "author": metadata.get("author", ""),
        "category": metadata.get("category", "general"), "accent": metadata.get("accent", "forest"),
        "active": active if isinstance(active, str) and active in visible else next(iter(visible)),
        "storyboard": board["notes"], "storyLinks": board["links"],
        "speechRules": metadata.get("speechRules", []) if owner else [],
        "settings": preferences if owner else {key: value for key, value in preferences.items()
                                                  if key in models.BookSettings.model_fields},
    }
    restored_meta = {key: snapshot[key] for key in ("author", "category", "accent", "active", "speechRules", "settings")}
    projected = len(dump(restored_meta).encode())
    projected += sum(len(dump(item).encode()) for item in board["notes"] + board["links"])
    manifest_bytes = 0
    file_bytes = 0
    files = []
    with ZipFile(buffer, "w", ZIP_DEFLATED, compresslevel=1) as archive:
        with archive.open("roman.json", "w") as entry:
            def write(data):
                nonlocal manifest_bytes
                block = data.encode()
                manifest_bytes += len(block)
                if manifest_bytes > settings.manifest_limit:
                    error(413, "manifest_limit")
                entry.write(block)

            write(dump(snapshot)[:-1] + ',"chapters":[')
            for i, chapter in enumerate(export_chapters(db, project, visible)):
                projected += projected_chapter_size(chapter)
                write(("," if i else "") + dump(chapter))
            write('],"assets":[')
            for i, material in enumerate(material_view(db, project, visible, owner)):
                asset = {key: value for key, value in material.items() if key not in {"chapters", "revision"}}
                serialized = dump(asset)
                projected += len(serialized.encode())
                write(("," if i else "") + serialized)
                if asset.get("file"):
                    rowid, size = db.execute(
                        "SELECT rowid,length(content) FROM materials WHERE project=? AND id=?", (project, asset["id"]),
                    ).fetchone()
                    if size is None or size > settings.file_limit:
                        error(413, "material_limit")
                    file_bytes += size
                    files.append((asset["file"], rowid))
            write("]}")
        if max(projected, manifest_bytes) + file_bytes > settings.project_limit:
            error(413, "archive_import_quota")
        archive.writestr("Material/", b"")
        for filename, rowid in files:
            with db.blobopen("materials", "content", rowid, readonly=True) as blob:
                with archive.open("Material/" + filename, "w") as entry:
                    copyfileobj(blob, entry, length=64 * 1024)
    if buffer.tell() > settings.archive_limit:
        error(413, "archive_size")


@router.get("/projects/{project}/export.scrpt")
def export_scrpt(project: models.Identifier, request: Request):
    settings = config(request)
    buffer = TemporaryFile(dir=settings.spool)
    try:
        with authorized(request) as (db, account):
            member = membership(db, project, account["id"])
            visible = readable_chapters(db, project, account["id"], member["role"])
            if not visible:
                error(409, "no_visible_chapters")
            zipped_export(buffer, db, project, member, visible, settings)
        length = buffer.tell()
        buffer.seek(0)
    except BaseException:
        buffer.close()
        raise

    def chunks():
        with buffer:
            yield from iter(lambda: buffer.read(64 * 1024), b"")

    return StreamingResponse(
        chunks(), media_type=MIME,
        headers={"Content-Disposition": f'attachment; filename="{project}.scrpt"', "Content-Length": str(length)},
    )
