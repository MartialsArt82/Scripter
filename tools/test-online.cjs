'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const os = require('node:os');
const path = require('node:path');
const { randomUUID, createCipheriv, createDecipheriv, randomBytes } = require('node:crypto');
const { endpoint, makeOnlineBridge, originOf } = require('../online-desktop.cjs');
const { OnlineError, ProjectSync, Journal, invitationCode, invitationLaunch } = require('../online-sync.js');

function memoryStore() {
  const values = new Map();
  return {
    get: async key => structuredClone(values.get(key)),
    put: async (key, value) => values.set(key, structuredClone(value)),
    remove: async key => values.delete(key),
    keys: async prefix => [...values.keys()].filter(key => key.startsWith(prefix))
  };
}

const sample = { title: 'Synthetic chapter', html: '<p>First version</p>', intent: '', goal: 300, revision: 1, comments_revision: 0 };
const local = { title: sample.title, html: '<p>Local draft</p>', intent: '', goal: 300 };

test('write-ahead drafts retain a request key on retry and keep edits made in flight', async () => {
  const store = memoryStore();
  const generation = randomUUID(), chapter = randomUUID();
  const journal = new Journal(store, 'project');
  await journal.save(generation, chapter, sample, local);
  const [draft] = await journal.list();
  const first = await journal.prepare(draft.key);
  assert.deepEqual(await new Journal(store, 'project').prepare(draft.key), first);
  const changed = { ...local, html: '<p>Additional paragraph</p>' };
  await journal.save(generation, chapter, sample, changed);
  assert.deepEqual(await journal.prepare(draft.key), first);
  await journal.accepted(draft.key, first, 2);
  const second = await journal.prepare(draft.key);
  assert.equal(second.base_revision, 2);
  assert.equal(second.html, changed.html);
  assert.notEqual(second.operation, first.operation);
});

test('restore generations and rights are enforced before sending an offline draft', async () => {
  const store = memoryStore(), account = randomUUID(), project = randomUUID(), chapter = randomUUID();
  const server = { id: randomUUID(), generation: randomUUID() };
  const earlier = server.generation;
  let level = 3, patch, removed = false;
  const sync = new ProjectSync(store, { ...server }, account, project, async (route, method, data, generation) => {
    if (route === '/server') return { ...server };
    if (route.endsWith('/sync')) return { server: { ...server }, reset: earlier !== server.generation,
      lifecycle: 'active', chapters: removed ? [] : [{ id: chapter, revision: 1, comments_revision: 0, level }] };
    if (method === 'PUT') { patch = { data, generation }; return { revision: 2 }; }
    return sample;
  });
  const first = await sync.pull();
  await sync.load(first, chapter);
  await sync.journal.save(earlier, chapter, sample, local);
  level = 1;
  await sync.sync();
  assert.equal(patch, undefined);
  assert.equal((await sync.journal.list()).length, 1);
  removed = true;
  await sync.sync();
  assert.equal(await sync.chapter(earlier, chapter), undefined);
  removed = false;
  level = 3;
  server.generation = randomUUID();
  await sync.sync();
  assert.equal(patch, undefined);
  const [oldDraft] = await sync.journal.list();
  await sync.journal.rebase(oldDraft.key, server.generation, chapter, sample, local);
  await sync.sync();
  assert.equal(patch.generation, server.generation);
  assert.equal(patch.data.base_revision, 1);
  assert.deepEqual((await sync.journal.list()).map(draft => draft.generation), [earlier]);
});

test('a concurrent edit records a conflict without replaying or discarding the local text', async () => {
  const store = memoryStore(), project = randomUUID(), chapter = randomUUID();
  const server = { id: randomUUID(), generation: randomUUID() };
  const conflict = randomUUID();
  let writes = 0;
  const sync = new ProjectSync(store, server, randomUUID(), project, async (route, method) => {
    if (method === 'PUT') {
      writes++;
      throw new OnlineError(409, { code: 'revision_conflict', conflict, revision: 2 });
    }
    return { server, reset: false, lifecycle: 'active', chapters: [{ id: chapter, revision: 2, level: 3 }] };
  });
  await sync.journal.save(server.generation, chapter, sample, local);
  await sync.sync();
  await sync.sync();
  const [draft] = await sync.journal.list();
  assert.equal(writes, 1);
  assert.deepEqual(draft.content, local);
  assert.equal(draft.issue.id, conflict);
});

test('invitation links match the configured HTTPS server and the intended account action', () => {
  const origin = 'https://test.example';
  const code = 'x'.repeat(43);
  const link = origin + '/account#invite=' + code;
  assert.equal(invitationCode(link, origin, 'invite'), code);
  assert.equal(invitationCode(code, origin, 'invite'), code);
  const native = 'scripter://invite?server=' + encodeURIComponent(origin) + '#invite=' + code;
  assert.deepEqual(invitationLaunch(native), { origin, code });
  assert.throws(() => invitationLaunch(native.replace('https', 'http')), /invalid_link/);
  assert.throws(() => invitationLaunch(native.replace('#invite=', '#reset=')), /invalid_link/);
  assert.throws(() => invitationCode(link, 'https://other.example', 'invite'), /invalid_link/);
  assert.throws(() => invitationCode(link, origin, 'verify'), /invalid_link/);
  assert.throws(() => originOf('http://test.example'), /invalid_origin/);
  assert.throws(() => endpoint(origin, '/account'), /invalid_request/);
});

test('the Electron transport keeps the bearer token in the native vault and revokes it on logout', async () => {
  const directory = await fs.mkdtemp(path.join(os.tmpdir(), 'scripter-online-test-'));
  const owner = randomUUID(), token = 'z'.repeat(43), key = randomBytes(32);
  let locked = false;
  const safeStorage = {
    isEncryptionAvailable: () => !locked,
    isAsyncEncryptionAvailable: async () => !locked,
    getSelectedStorageBackend: () => 'kwallet6',
    encryptString(value) {
      const iv = randomBytes(16);
      const cipher = createCipheriv('aes-256-cbc', key, iv);
      return Buffer.concat([iv, cipher.update(value), cipher.final()]);
    },
    decryptString(value) {
      const cipher = createDecipheriv('aes-256-cbc', key, value.subarray(0, 16));
      return Buffer.concat([cipher.update(value.subarray(16)), cipher.final()]).toString();
    },
    async encryptStringAsync(value) { return this.encryptString(value); },
    async decryptStringAsync(value) { return { result: this.decryptString(value) }; }
  };
  let auth;
  const opts = { directory, safeStorage, fetchImpl: async (url, options) => {
    assert.equal(url.origin, 'https://test.example');
    assert.equal(options.redirect, 'error');
    auth = options.headers.authorization;
    if (url.pathname === '/v1/auth/login') {
      return Response.json({ id: owner, token, name: 'Synthetic', expires: Math.floor(Date.now() / 1000) + 60 });
    }
    return Response.json({ id: owner });
  } };
  try {
    let bridge = makeOnlineBridge(opts);
    await bridge('configure', { origin: 'https://test.example/' });
    assert.deepEqual((await bridge('login', { email: 'owner@example.test', password: 'synthetic' })).data, { id: owner, name: 'Synthetic' });
    const onDisk = await fs.readFile(path.join(directory, 'online-session.bin'));
    assert.equal(onDisk.includes(token), false);
    await assert.rejects(bridge('request', { route: '/v1/auth/login', method: 'POST' }), /invalid_request/);
    await assert.rejects(bridge('configure', { origin: 'https://other.example' }), /sign_out_first/);
    bridge = makeOnlineBridge(opts);
    locked = true;
    assert.deepEqual(await bridge('status'), { origin: 'https://test.example', account: null, durable: false });
    locked = false;
    assert.deepEqual((await bridge('status')).account, { id: owner, name: 'Synthetic' });
    await bridge('request', { route: '/v1/auth/me' });
    assert.equal(auth, 'Bearer ' + token);
    await bridge('logout');
    assert.equal((await bridge('status')).account, null);
    await assert.rejects(fs.stat(path.join(directory, 'online-session.bin')), { code: 'ENOENT' });
  } finally { await fs.rm(directory, { recursive: true, force: true }); }
});
