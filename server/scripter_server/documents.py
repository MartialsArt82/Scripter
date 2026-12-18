import base64
import binascii
import json
import re
from html.parser import HTMLParser

import nh3

from .models import CHAPTER_HTML_LIMIT
from .security import error

FORMATTING = re.compile(
    r"(?:text-align: *(?:left|right|center|justify)|text-decoration(?:-line)?: *"
    r"(?:underline|line-through)|font-style: *italic|font-weight: *(?:bold|[1-9]00))", re.I
)
PALETTE = {(255, 234, 151), (200, 237, 191), (192, 228, 255), (255, 207, 224),
           (255, 216, 177), (231, 210, 252)}
RGB = re.compile(r"background-color:\s*rgb\(\s*(\d{1,3}),\s*(\d{1,3}),\s*(\d{1,3})\s*\)", re.I)
ID = re.compile(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}")
TAGS = set("a b blockquote br code del div em font h1 h2 h3 h4 h5 h6 hr i img li ol p pre s span strike strong sub sup table tbody td th thead tr u ul".split())
DATA_IMAGE = re.compile(r"data:image/(png|jpeg|gif|webp|avif|bmp);base64,([A-Za-z0-9+/=]+)", re.I)


def dump(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def unpack(row, column="payload"):
    return json.loads(row[column])


def image_matches(kind, raw):
    signatures = {"png": b"\x89PNG\r\n\x1a\n", "jpeg": b"\xff\xd8\xff",
                  "gif": b"GIF8", "bmp": b"BM"}
    if kind in signatures:
        return raw.startswith(signatures[kind])
    if kind == "webp":
        return raw.startswith(b"RIFF") and raw[8:12] == b"WEBP"
    return raw[4:12] in (b"ftypavif", b"ftypavis")


def sanitize_attribute(tag, name, value):
    if name == "style":
        valid = []
        for candidate in value.split(";"):
            declaration = candidate.strip()
            rgb = RGB.fullmatch(declaration)
            if FORMATTING.fullmatch(declaration) or (rgb and tuple(map(int, rgb.groups())) in PALETTE):
                valid.append(declaration)
        return "; ".join(valid) or None
    if name == "data-comment-id":
        return value if ID.fullmatch(value) else None
    if name == "src":
        image = DATA_IMAGE.fullmatch(value)
        if not image or len(image[2]) > 460000:
            return None
        try:
            content = base64.b64decode(image[2], validate=True)
        except binascii.Error:
            return None
        return value if image_matches(image[1].lower(), content) else None
    if name == "href":
        return value if re.match(r"https?://[^\s]+", value, re.I) and not re.search(r"[\s\x00-\x1f]", value) else None
    return value


def clean_html(value):
    return nh3.clean(
        value, tags=TAGS, clean_content_tags={"script", "style", "iframe", "object", "svg", "math"},
        attributes={"*": {"style", "align", "dir", "title"}, "a": {"href"},
                    "span": {"data-comment-id"}, "img": {"alt", "src"},
                    "td": {"colspan", "rowspan"}, "th": {"colspan", "rowspan"}},
        attribute_filter=sanitize_attribute, url_schemes={"http", "https", "data"},
        link_rel=None, strip_comments=True,
    )


class VisibleText(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []

    def handle_data(self, data):
        self.parts.append(data)


def search_text(markup):
    parser = VisibleText()
    parser.feed(markup)
    return " ".join(parser.parts)


def chapter_payload(chapter):
    data = chapter.model_dump(include={"title", "html", "goal", "intent"})
    data["html"] = clean_html(data["html"])
    if len(data["html"]) > CHAPTER_HTML_LIMIT:
        error(413, "chapter_html_limit")
    return data


def quota(db, settings, project, extra):
    used = db.execute(
        """SELECT
        (SELECT coalesce(sum(length(CAST(metadata AS BLOB))),0) FROM projects WHERE id=:p) +
        (SELECT coalesce(sum(length(CAST(payload AS BLOB))),0) FROM chapters WHERE project=:p) +
        (SELECT coalesce(sum(length(CAST(payload AS BLOB))),0) FROM revisions WHERE project=:p) +
        (SELECT coalesce(sum(length(CAST(payload AS BLOB))),0) FROM conflicts WHERE project=:p) +
        (SELECT coalesce(sum(length(CAST(payload AS BLOB))),0) FROM comments WHERE project=:p) +
        (SELECT coalesce(sum(length(CAST(payload AS BLOB))),0) FROM notes WHERE project=:p) +
        (SELECT coalesce(sum(length(CAST(payload AS BLOB))),0) FROM note_links WHERE project=:p) +
        (SELECT coalesce(sum(coalesce(length(content),0)+length(CAST(payload AS BLOB))),0)
         FROM materials WHERE project=:p) +
        (SELECT coalesce(sum(coalesce(length(content),0)+length(CAST(payload AS BLOB))),0)
         FROM material_history WHERE project=:p)""",
        {"p": project},
    ).fetchone()[0]
    if used + extra > settings.project_limit:
        error(413, "project_quota")
