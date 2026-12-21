'use strict';

const fs = require('node:fs/promises');
const { createWriteStream } = require('node:fs');
const { pipeline } = require('node:stream/promises');
const { Readable, Transform } = require('node:stream');
const path = require('node:path');
const { randomUUID } = require('node:crypto');

const DEFAULT_ORIGIN = 'https://scripter.pwserver.ipv64.de';
const UUID = /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/;
const TOKEN = /^[A-Za-z0-9_-]{43}$/;
const API_PATH = /^\/v1\/(?:server|projects(?:\/[a-z0-9./-]+)?|invites\/(?:accept|inspect)|auth\/(?:register|verify(?:\/request)?|login|me|logout(?:\/all)?|reset(?:\/request)?|password|account-deletion))(?:\?[a-zA-Z0-9_=&.-]+)?$/;
const LIMIT = 80 * 1024 * 1024;
const JSON_LIMIT = 12 * 1024 * 1024;

function originOf(value) {
  let url;
  try { url = new URL(value); } catch { throw new Error('invalid_origin'); }
  if (url.protocol !== 'https:' || !url.hostname || url.username || url.password || url.pathname !== '/' ||
      url.search || url.hash) throw new Error('invalid_origin');
  return url.origin;
}

function endpoint(origin, route) {
  if (!API_PATH.test(route) || route.split('?')[0].split('/').some(part => part === '.' || part === '..')) {
    throw new Error('invalid_request');
  }
  return new URL(origin + route);
}

function bounded(limit) {
  let total = 0;
  return new Transform({ transform(chunk, _encoding, done) {
    total += chunk.length;
    done(total > limit ? new Error('file_limit') : null, chunk);
  } });
}

async function parseResponse(response) {
  if (!response.body) return null;
  const chunks = [];
  let length = 0;
  for await (const chunk of response.body) {
    length += chunk.length;
    if (length > JSON_LIMIT) throw new Error('response_limit');
    chunks.push(chunk);
  }
  return length ? JSON.parse(Buffer.concat(chunks).toString('utf8')) : null;
}

function makeOnlineBridge({ directory, safeStorage, dialog, window, fetchImpl = fetch }) {
  const preferences = path.join(directory, 'online-settings.json');
  const vault = path.join(directory, 'online-session.bin');
  const linux = process.platform === 'linux';
  async function secure() {
    try {
      if (!linux) return await safeStorage.isAsyncEncryptionAvailable();
      return safeStorage.isEncryptionAvailable() &&
        ['gnome_libsecret', 'kwallet', 'kwallet5', 'kwallet6'].includes(safeStorage.getSelectedStorageBackend());
    } catch { return false; }
  }
  const encrypt = value => linux ? safeStorage.encryptString(value) : safeStorage.encryptStringAsync(value);
  const decrypt = async value => linux ? safeStorage.decryptString(value) :
    (await safeStorage.decryptStringAsync(value)).result;
  let session;

  async function atomic(filename, value) {
    const temp = filename + '.' + randomUUID();
    try {
      await fs.writeFile(temp, value, { mode: 0o600, flag: 'wx' });
      await fs.rename(temp, filename);
    } finally { await fs.rm(temp, { force: true }); }
  }

  async function origin() {
    try { return originOf(JSON.parse(await fs.readFile(preferences, 'utf8')).origin); }
    catch (error) {
      if (error.code === 'ENOENT') return DEFAULT_ORIGIN;
      throw new Error('invalid_origin');
    }
  }

  async function current() {
    if (session === undefined) {
      try {
        const encrypted = await fs.readFile(vault);
        if (!await secure()) return null;
        const saved = JSON.parse(await decrypt(encrypted));
        if (saved.origin === await origin() && TOKEN.test(saved.token) &&
            UUID.test(saved.id) && Number.isSafeInteger(saved.expires) &&
            saved.expires > Date.now() / 1000) session = saved;
        else await clear();
      } catch (error) {
        if (error.code === 'ENOENT') session = null;
        // A locked keychain can become available again during this app run.
      }
    }
    if (session?.expires <= Date.now() / 1000) await clear();
    return session;
  }

  async function clear() {
    session = null;
    await fs.rm(vault, { force: true });
  }

  async function send(route, method = 'GET', body, generation, extra = {}) {
    const target = await origin();
    const url = endpoint(target, route);
    const auth = await current();
    const headers = { accept: 'application/json', ...extra.headers };
    if (auth?.origin === target) headers.authorization = 'Bearer ' + auth.token;
    if (generation !== undefined) {
      if (!UUID.test(generation)) throw new Error('invalid_request');
      headers['X-Scripter-Generation'] = generation;
    }
    if (body !== undefined) {
      body = JSON.stringify(body);
      if (Buffer.byteLength(body) > 6 * 1024 * 1024) throw new Error('file_limit');
      headers['content-type'] = 'application/json';
    }
    const response = await fetchImpl(url, {
      method, headers, body: extra.body ?? body, redirect: 'error',
      signal: AbortSignal.timeout(extra.body || extra.download ? 120000 : 20000),
      ...(extra.body ? { duplex: 'half' } : {})
    });
    if (response.status === 401 && route !== '/v1/auth/login') await clear();
    return response;
  }

  async function request(args) {
    const { route, method = 'GET', body, generation } = args;
    if (!['GET', 'POST', 'PUT', 'PATCH', 'DELETE'].includes(method) ||
        ['/v1/auth/login', '/v1/auth/logout', '/v1/auth/logout/all', '/v1/auth/password'].includes(route.split('?')[0]) ||
        (route.split('?')[0] === '/v1/auth/account-deletion' && method !== 'GET')) {
      throw new Error('invalid_request');
    }
    const response = await send(route, method, body, generation);
    return { status: response.status, data: await parseResponse(response) };
  }

  async function upload({ project, material, revision, generation, operation }) {
    const scrpt = !project;
    if ((!scrpt && (!UUID.test(project) || !UUID.test(material))) || (scrpt && !UUID.test(operation)) ||
        (revision !== undefined && (!Number.isSafeInteger(revision) || revision < 1))) throw new Error('invalid_request');
    const chosen = await dialog.showOpenDialog(window(), {
      properties: ['openFile'], ...(scrpt ? { filters: [{ name: 'Scripter', extensions: ['scrpt'] }] } : {})
    });
    if (chosen.canceled) return null;
    const filename = chosen.filePaths[0];
    const limit = scrpt ? LIMIT : 12 * 1024 * 1024;
    const file = await fs.open(filename, 'r');
    try {
      const size = (await file.stat()).size;
      if (size > limit) throw new Error('file_limit');
      const route = scrpt ? '/v1/projects/import' :
        '/v1/projects/' + project + '/materials/' + material + (revision ? '?base_revision=' + revision : '');
      const headers = { 'content-type': 'application/octet-stream' };
      if (scrpt) headers['Idempotency-Key'] = operation;
      else {
        const name = path.basename(filename).normalize('NFKD').replace(/[^ -~]|[\\/]/g, '_').slice(-200);
        headers['X-Material-Name'] = name;
      }
      const stream = size ? file.createReadStream({ autoClose: false, end: size - 1 }) : Readable.from([]);
      try {
        const response = await send(route, scrpt ? 'POST' : 'PUT', undefined, generation,
          { headers, body: stream });
        return { status: response.status, data: await parseResponse(response) };
      } finally { stream.destroy(); }
    } finally { await file.close(); }
  }

  async function download({ project, material }) {
    if (!UUID.test(project) || (material && !UUID.test(material))) throw new Error('invalid_request');
    const response = await send('/v1/projects/' + project + (material ? '/materials/' + material : '/export.scrpt'),
      'GET', undefined, undefined, { download: true });
    if (!response.ok) return { status: response.status, data: await parseResponse(response) };
    const supplied = /filename="([a-zA-Z0-9.-]+)"/.exec(response.headers.get('content-disposition') || '')?.[1];
    let temp;
    try {
      const choice = await dialog.showSaveDialog(window(), { defaultPath: supplied || (material || project + '.scrpt') });
      if (choice.canceled) return null;
      temp = choice.filePath + '.' + randomUUID() + '.part';
      await pipeline(Readable.fromWeb(response.body), bounded(LIMIT), createWriteStream(temp, { flags: 'wx', mode: 0o600 }));
      await fs.rename(temp, choice.filePath);
      return { status: 200, data: null };
    } finally {
      if (!response.body.locked) await response.body.cancel().catch(() => {});
      if (temp) await fs.rm(temp, { force: true });
    }
  }

  // Serializing these operations keeps uploads, logouts and user/server changes ordered.
  let serial = Promise.resolve();
  return (operation, args = {}) => {
    const result = serial.then(async () => {
      switch (operation) {
        case 'status': {
          const auth = await current();
          return { origin: await origin(), account: auth ? { id: auth.id, name: auth.name } : null,
            durable: await secure() };
        }
        case 'configure': {
          const next = originOf(args.origin);
          if (next !== await origin()) {
            if (await current()) throw new Error('sign_out_first');
            await clear();
            await atomic(preferences, JSON.stringify({ origin: next }));
          }
          return next;
        }
        case 'login': {
          const target = await origin();
          if (await current()) throw new Error('sign_out_first');
          const response = await send('/v1/auth/login', 'POST', { email: args.email, password: args.password });
          const data = await parseResponse(response);
          if (!response.ok) return { status: response.status, data };
          if (!TOKEN.test(data.token) || !UUID.test(data.id) || !Number.isSafeInteger(data.expires)) throw new Error('invalid_response');
          const next = { origin: target, token: data.token, id: data.id, name: String(data.name), expires: data.expires };
          if (await secure()) await atomic(vault, await encrypt(JSON.stringify(next)));
          session = next;
          return { status: response.status, data: { id: next.id, name: next.name } };
        }
        case 'logout': {
          try {
            if (await current()) {
              const response = await send('/v1/auth/logout' + (args.all ? '/all' : ''), 'POST');
              if (!response.ok && response.status !== 401) throw new Error('online_unavailable');
            }
          } finally { await clear(); }
          return true;
        }
        case 'forget': await clear(); return true;
        case 'password':
        case 'deleteAccount': {
          const route = operation === 'password' ? '/v1/auth/password' : '/v1/auth/account-deletion';
          const response = await send(route, 'POST', args);
          if (response.ok) await clear();
          return { status: response.status, data: await parseResponse(response) };
        }
        case 'request': return request(args);
        case 'upload': return upload(args);
        case 'download': return download(args);
        default: throw new Error('invalid_request');
      }
    });
    serial = result.catch(() => {});
    return result;
  };
}

module.exports = { makeOnlineBridge, originOf, endpoint };
