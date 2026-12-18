"""Drive the isolated Compose service from inside its API container."""

from io import BytesIO
import json
import os
import sys
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4
from zipfile import ZipFile


def uid():
    return str(uuid4())


def call(path, method="GET", body=None, token=None, generation=None, expected=200, headers=None):
    headers = dict(headers or {})
    if token:
        headers["Authorization"] = "Bearer " + token
    if generation:
        headers["X-Scripter-Generation"] = generation
    if isinstance(body, dict):
        headers["Content-Type"] = "application/json"
        body = json.dumps(body).encode()
    origin = os.environ.get("SCRIPTER_TEST_ORIGIN", "http://127.0.0.1:8081")
    request = Request(origin + "/v1" + path, data=body, headers=headers, method=method)
    try:
        response = urlopen(request, timeout=8)
    except HTTPError as error:
        response = error
    with response:
        assert response.status == expected, (method, path, response.status, expected)
        raw = response.read()
        return json.loads(raw) if response.headers.get_content_type() == "application/json" else raw


def login(password, status=200):
    return call("/auth/login", "POST", {"email": "recovery@example.com", "password": password}, expected=status)


mode = sys.argv[1]
server = call("/server")
generation = server["generation"]
initial = "Fixture initial passphrase 2026"
material = b"Synthetic archived attachment bytes"

if mode == "seed":
    session = login(initial)["token"]
    project = call("/projects", "POST", {"title": "Synthetic novel"}, session, generation, 201)["id"]
    root = "/projects/" + project
    chapter = call(root + "/chapters", "POST", {"title": "Initial chapter"}, session, generation, 201)["id"]
    chapter_path = root + "/chapters/" + chapter
    call(chapter_path, "PUT", {
        "base_revision": 1, "operation": uid(), "title": "Before backup", "html": "<p>Synthetic text</p>"
    }, session, generation)
    comment = uid()
    call(chapter_path + "/comments", "POST", {"id": comment, "body": "Synthetic remark"}, session, generation, 201)
    call(chapter_path + "/comments", "POST", {
        "id": uid(), "parent": comment, "body": "Synthetic reply"
    }, session, generation, 201)
    call(root + "/board", "PUT", {"base_revision": 0, "notes": [
        {"id": uid(), "title": "Synthetic note", "chapters": [chapter]}
    ], "links": []}, session, generation)
    asset = uid()
    call(root + "/materials/" + asset, "PUT", material, session, generation, 201,
         {"X-Material-Name": "attachment.txt", "Content-Type": "application/octet-stream"})
    print(json.dumps({"project": project, "chapter": chapter, "asset": asset,
                      "server": server, "session": session}))
else:
    info = json.loads(sys.argv[2])
    root = "/projects/" + info["project"]
    chapter_path = root + "/chapters/" + info["chapter"]
    expected_change = {"base_revision": 2, "operation": uid(), "title": "After backup", "html": "<p>Later draft</p>"}
    if mode == "change":
        call(chapter_path, "PUT", expected_change, info["session"], generation)
    elif mode == "quarantine":
        assert info["server"]["id"] == server["id"]
        assert info["server"]["generation"] != generation
        call(root, token=info["session"], expected=401)
        login(initial, 401)
    elif mode == "verify":
        session = login("Fixture replacement phrase 2026")["token"]
        assert call(root, token=session)["lifecycle"] == "archived"
        assert call(chapter_path, token=session)["title"] == "Before backup"
        assert len(call(chapter_path + "/history", token=session)) == 2
        comments = call(chapter_path + "/comments", token=session)["comments"]
        assert [row["body"] for row in comments] == ["Synthetic remark", "Synthetic reply"]
        assert call(root + "/board", token=session)["notes"][0]["title"] == "Synthetic note"
        assert call(root + "/materials/" + info["asset"], token=session) == material
        with ZipFile(BytesIO(call(root + "/export.scrpt", token=session))) as archive:
            manifest = json.loads(archive.read("roman.json"))
            assert manifest["chapters"][0]["title"] == "Before backup"
            assert archive.read("Material/" + manifest["assets"][0]["file"]) == material
        call(chapter_path, "PUT", expected_change, session, info["server"]["generation"], 409)
    else:
        raise ValueError(mode)
