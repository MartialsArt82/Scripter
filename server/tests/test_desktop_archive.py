import json
from pathlib import Path
import shutil
import subprocess

import pytest

from test_server import identifier, make_archive, scenario

ROOT = Path(__file__).resolve().parents[2]


def test_roundtrip_with_existing_desktop_scrpt(scenario, tmp_path):
    if not shutil.which("node") or not (ROOT / "node_modules" / "yauzl").exists():
        pytest.skip("Optional integration check requires the existing desktop Node dependencies")
    node = r"""
const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const path = require('node:path');
const [operation, root, dir, filename] = process.argv.slice(1);
const packageIO = require(path.join(root, 'project-archive.cjs'));
(async () => {
  if (operation === 'write') {
    const raw = await fs.readFile(path.join(dir, 'roman.json'), 'utf8');
    await packageIO.writeArchive(filename, raw, dir, null);
  } else {
    await packageIO.readArchive(filename, dir, true);
    const roman = JSON.parse(await fs.readFile(path.join(dir, 'roman.json'), 'utf8'));
    assert.equal(roman.chapters[0].comments[0].replies.join(','), 'A,B');
    assert.match(roman.chapters[0].html, /<strong>Synthetischer Text.<\/strong>/);
    assert.equal(await fs.readFile(path.join(dir,'Material',roman.assets[0].file),'utf8'),'fixture file');
  }
})().catch(error => { console.error(error.message); process.exitCode = 1; });
"""
    _, document = make_archive()
    source = tmp_path / "source"
    (source / "Material").mkdir(parents=True)
    (source / "roman.json").write_text(json.dumps(document))
    (source / "Material" / document["assets"][0]["file"]).write_bytes(b"fixture file")
    original, exported = tmp_path / "original.scrpt", tmp_path / "exported.scrpt"
    subprocess.run(["node", "-e", node, "write", str(ROOT), str(source), str(original)], check=True)
    content = original.read_bytes()
    owner = scenario.account("synthetic-desktop")["token"]
    project = scenario.request("POST", "/projects/import", owner, 201,
                               headers={"Idempotency-Key": identifier()}, content=content).json()["id"]
    exported.write_bytes(scenario.request("GET", f"/projects/{project}/export.scrpt", owner).content)
    subprocess.run(["node", "-e", node, "read", str(ROOT), str(tmp_path / "export"), str(exported)], check=True)
    assert original.read_bytes() == content
