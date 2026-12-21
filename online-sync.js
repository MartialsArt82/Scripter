'use strict';

globalThis.scripterOnlineSync = (() => {
  class OnlineError extends Error {
    constructor(status, detail) {
      super(typeof detail === 'string' ? detail : detail?.code || 'online_unavailable');
      this.status = status;
      this.detail = detail;
    }
  }

  function response(result) {
    if (result === null) return null;
    if (result.status >= 200 && result.status < 300) return result.data;
    const detail = result.data?.detail ?? result.data;
    throw new OnlineError(result.status, detail);
  }

  function diskStore() {
    let opening;
    function open() {
      opening ??= new Promise((resolve, reject) => {
        const request = indexedDB.open('scripter-online-v1', 1);
        request.onupgradeneeded = () => request.result.createObjectStore('records');
        request.onsuccess = () => resolve(request.result);
        request.onerror = () => reject(new Error('local_storage'));
        request.onblocked = () => reject(new Error('local_storage'));
      });
      return opening;
    }
    async function perform(method, value, key) {
      const db = await open();
      return new Promise((resolve, reject) => {
        const write = method === 'put' || method === 'delete';
        const tx = db.transaction('records', write ? 'readwrite' : 'readonly',
          write ? { durability: 'strict' } : undefined);
        const object = tx.objectStore('records');
        const request = method === 'put' ? object.put(value, key) : object[method](key);
        tx.oncomplete = () => resolve(request.result);
        tx.onabort = tx.onerror = () => reject(new Error('local_storage'));
      });
    }
    return {
      get: key => perform('get', null, key),
      put: (key, value) => perform('put', value, key),
      remove: key => perform('delete', null, key),
      keys: prefix => perform('getAllKeys', null, IDBKeyRange.bound(prefix, prefix + '\uffff'))
    };
  }

  const accountKey = (origin, account) => 'account/' + encodeURIComponent(origin) + '/' + account;
  const projectKey = (server, account, project) => 'project/' + server + '/' + account + '/' + project;
  const chapterKey = (scope, id) => scope + '/' + id;
  const manuscript = item => ({
    title: item.title, html: item.html, intent: item.intent ?? '', goal: item.goal ?? 0
  });
  const same = (left, right) => Object.keys(left).every(key => left[key] === right[key]);
  const order = (left, right) => right.updated - left.updated;
  const uuid = () => crypto.randomUUID();

  class Journal {
    constructor(store, root) {
      this.store = store;
      this.prefix = root + '/draft/';
      this.serial = Promise.resolve();
    }

    key(generation, chapter) {
      return this.prefix + generation + '/' + chapter;
    }

    write(action) {
      const result = this.serial.then(action);
      this.serial = result.catch(() => {});
      return result;
    }

    save(generation, chapter, base, content) {
      return this.write(async () => {
        const key = this.key(generation, chapter);
        const existing = await this.store.get(key);
        if (!existing && same(content, manuscript(base))) return;
        const draft = existing || { key, generation, chapter, base: base.revision, baseContent: manuscript(base) };
        draft.content = content;
        draft.updated = Date.now();
        if (!draft.pending && !draft.issue && same(content, draft.baseContent)) await this.store.remove(key);
        else await this.store.put(key, draft);
      });
    }

    async list() {
      await this.serial;
      return (await Promise.all((await this.store.keys(this.prefix)).map(key => this.store.get(key))))
        .filter(Boolean).sort(order);
    }

    prepare(key) {
      return this.write(async () => {
        const draft = await this.store.get(key);
        if (!draft || draft.issue) return null;
        if (!draft.pending) {
          draft.pending = { ...draft.content, base_revision: draft.base, operation: uuid() };
          await this.store.put(key, draft);
        }
        return draft.pending;
      });
    }

    accepted(key, request, revision) {
      return this.write(async () => {
        const draft = await this.store.get(key);
        if (draft?.pending?.operation !== request.operation) return;
        if (same(draft.content, request)) {
          await this.store.remove(key);
        } else {
          draft.base = revision;
          draft.baseContent = manuscript(request);
          delete draft.pending;
          await this.store.put(key, draft);
        }
      });
    }

    blocked(key, issue) {
      return this.write(async () => {
        const draft = await this.store.get(key);
        if (!draft) return;
        draft.issue = issue;
        await this.store.put(key, draft);
      });
    }

    rebase(oldKey, generation, chapter, base, content) {
      return this.write(async () => {
        const key = this.key(generation, chapter);
        // Keep the older copy when it belongs to a previous server generation.
        if (oldKey !== key && await this.store.get(key)) throw new Error('draft_exists');
        await this.store.put(key, {
          key, generation, chapter, base: base.revision, baseContent: manuscript(base),
          content, updated: Date.now()
        });
      });
    }

    remove(key) {
      if (!key.startsWith(this.prefix)) throw new Error('invalid_request');
      return this.write(() => this.store.remove(key));
    }
  }

  class ProjectSync {
    constructor(store, server, account, project, api, showLocked = false) {
      this.store = store;
      this.server = server;
      this.project = project;
      this.path = '/projects/' + project;
      this.root = projectKey(server.id, account, project);
      this.api = api;
      this.syncPath = this.path + (showLocked ? '/sync?show_locked=true' : '/sync');
      this.journal = new Journal(store, this.root);
    }

    async cached() {
      return this.store.get(this.root + '/index');
    }

    async pull() {
      const old = await this.cached();
      const known = {};
      if (old?.server.id === this.server.id) {
        for (const chapter of old.chapters) {
          const content = await this.chapter(old.server.generation, chapter.id);
          // A cached payload can lag behind the last index. Compare the payload itself.
          if (content) known[chapter.id] = [content.revision, content.comments_revision];
        }
      }
      const index = await this.api(this.syncPath, 'POST', {
        known, ...(old?.server.generation ? { generation: old.server.generation } : {})
      });
      if (index.server.id !== this.server.id) throw new OnlineError(409, 'server_changed');
      await this.store.put(this.root + '/index', index);
      // A revoked chapter must never be shown via the offline projection.
      // Drafts are separate and kept for the person who wrote them.
      if (old) {
        const visible = new Set(index.chapters.map(item => item.id));
        for (const chapter of old.chapters) {
          if (index.reset || !visible.has(chapter.id)) {
            await this.store.remove(this.chapterKey(old.server.generation, chapter.id));
          }
        }
      }
      return index;
    }

    chapterKey(generation, chapter) {
      return chapterKey(this.root + '/chapter/' + generation, chapter);
    }

    chapter(generation, chapter) {
      return this.store.get(this.chapterKey(generation, chapter));
    }

    async load(index, id, connected = true) {
      const visible = index.chapters.find(chapter => chapter.id === id);
      if (!visible) throw new OnlineError(404, 'not_found');
      const generation = index.server.generation;
      const key = this.chapterKey(generation, id);
      let item = await this.store.get(key);
      if (connected && (!item || item.revision !== visible.revision || item.comments_revision !== visible.comments_revision)) {
        const snapshot = await this.api(this.path + '/chapters/' + id);
        // A generation can change between the index request and the chapter request.
        const check = await this.api('/server');
        if (check.id !== index.server.id || check.generation !== generation) throw new OnlineError(409, 'generation_changed');
        item = snapshot;
        await this.store.put(key, item);
      }
      if (!item) throw new OnlineError(0, 'chapter_not_cached');
      const draft = (await this.journal.list()).find(copy => copy.chapter === id && copy.generation === generation);
      return { item, draft, level: visible.level };
    }

    async sync() {
      let index = await this.pull();
      const access = new Map(index.chapters.map(item => [item.id, item.level]));
      let changed = false;
      for (const draft of await this.journal.list()) {
        if (draft.generation !== index.server.generation || draft.issue ||
            index.lifecycle !== 'active' || access.get(draft.chapter) !== 3) continue;
        const request = await this.journal.prepare(draft.key);
        if (!request) continue;
        try {
          const result = await this.api(this.path + '/chapters/' + draft.chapter, 'PUT', request, draft.generation);
          await this.journal.accepted(draft.key, request, result.revision);
          changed = true;
        } catch (error) {
          if (error.message === 'revision_conflict') {
            await this.journal.blocked(draft.key, {
              code: error.message, id: error.detail.conflict, revision: error.detail.revision
            });
            changed = true;
            continue;
          }
          if (error.status === 403 || error.status === 404) {
            changed = true;
            continue;
          }
          throw error;
        }
      }
      if (changed) index = await this.pull();
      return index;
    }

    async revokeProjection() {
      await this.store.remove(this.root + '/index');
      for (const key of await this.store.keys(this.root + '/chapter/')) await this.store.remove(key);
    }
  }

  function invitationCode(input, origin, purpose) {
    const raw = input.trim();
    if (/^[A-Za-z0-9_-]{43}$/.test(raw)) return raw;
    let url;
    try { url = new URL(raw); } catch { throw new Error('invalid_link'); }
    const token = new URLSearchParams(url.hash.slice(1)).get(purpose);
    if (url.origin !== origin || url.pathname !== '/account' || url.username || url.password ||
        !/^[A-Za-z0-9_-]{43}$/.test(token || '')) throw new Error('invalid_link');
    return token;
  }

  function invitationLaunch(input) {
    let url, origin;
    try {
      url = new URL(input);
      origin = new URL(url.searchParams.get('server'));
    } catch { throw new Error('invalid_link'); }
    if (url.protocol !== 'scripter:' || url.host !== 'invite' || (url.pathname !== '' && url.pathname !== '/') ||
        url.username || url.password || origin.protocol !== 'https:' || origin.username || origin.password ||
        origin.pathname !== '/' || origin.search || origin.hash) throw new Error('invalid_link');
    const code = url.searchParams.get('invite') || new URLSearchParams(url.hash.slice(1)).get('invite') || '';
    if (!/^[A-Za-z0-9_-]{43}$/.test(code)) throw new Error('invalid_link');
    return { origin: origin.origin, code };
  }

  return { OnlineError, response, diskStore, accountKey, manuscript, Journal, ProjectSync, invitationCode, invitationLaunch };
})();

if (typeof module !== 'undefined') module.exports = globalThis.scripterOnlineSync;
