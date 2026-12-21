'use strict';

const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const { mkdtempSync, writeFileSync } = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { randomUUID } = require('node:crypto');
const { app, dialog, ipcMain } = require('electron');
const { setTimeout: delay } = require('node:timers/promises');
const { bookHtml } = require('../core.cjs');

function onlineFixture() {
  const origin = 'https://workshop.example';
  const server = { id: randomUUID(), generation: randomUUID() };
  const project = { id: randomUUID(), title: 'Online smoke project', role: 'author', lifecycle: 'active' };
  const editable = { id: randomUUID(), title: 'Editable', html: '<p>Draft</p>', intent: '', goal: 80, revision: 1, comments_revision: 0 };
  const readonly = { ...editable, id: randomUUID(), title: 'Readable', html: '<p>Read only</p>' };
  const account = { id: randomUUID(), name: 'Test author', token: 't'.repeat(43), expires: Math.floor(Date.now() / 1000) + 600 };
  let canReadEditable = true;
  let reachable = true;
  let releaseSync;
  let syncDelay;
  let release = 'v' + require('../package.json').version;
  let registration, confirmation;
  let deletion;
  const fetch = globalThis.fetch;
  globalThis.fetch = async (url, options) => {
    if (String(url) === 'https://api.github.com/repos/MartialsArt82/Scripter/releases/latest') {
      return Response.json({ tag_name: release, assets: [] });
    }
    if (url.origin !== origin) return fetch(url, options);
    if (!reachable) throw new Error('Synthetic network interruption');
    if (url.pathname === '/v1/auth/login') return Response.json(account);
    if (url.pathname === '/v1/auth/register') {
      registration = JSON.parse(options.body);
      return Response.json({ status: 'accepted' }, { status: 202 });
    }
    if (url.pathname === '/v1/auth/verify') {
      confirmation = JSON.parse(options.body);
      return Response.json({ status: 'verified' });
    }
    if (url.pathname === '/v1/invites/inspect') {
      assert.equal(JSON.parse(options.body).token, 'i'.repeat(43));
      return Response.json({ email: 'new-writer@example.com', title: project.title, registration_needed: true });
    }
    assert.equal(options.headers.authorization, 'Bearer ' + account.token);
    if (url.pathname === '/v1/auth/account-deletion') {
      if (options.method === 'POST') {
        deletion = JSON.parse(options.body);
        return Response.json({ status: 'deleted' });
      }
      return Response.json({ confirmation: 'f'.repeat(64), projects: [{ title: 'Online novel without successor', successor: null }] });
    }
    if (url.pathname === '/v1/server') return Response.json(server);
    if (url.pathname === '/v1/projects') return Response.json([project]);
    const root = '/v1/projects/' + project.id;
    if (url.pathname === root + '/sync') {
      if (syncDelay) await syncDelay;
      assert.equal(url.searchParams.get('show_locked'), 'true');
      const row = ({ id, title, revision, comments_revision }, level, position) => ({ id, title, revision, comments_revision, level, position });
      return Response.json({ ...project, server,
        chapters: [...(canReadEditable ? [row(editable, 3, 0)] : []), row(readonly, 1, 2)],
        locked_positions: canReadEditable ? [1] : [0, 1]
      });
    }
    if (url.pathname.endsWith('/presence')) return Response.json([]);
    if (url.pathname.endsWith('/comments')) return Response.json({ comments: [] });
    if (url.pathname === root + '/chapters/' + readonly.id) return Response.json(readonly);
    if (url.pathname === root + '/chapters/' + editable.id && canReadEditable) {
      if (options.method === 'PUT') {
        const change = JSON.parse(options.body);
        assert.equal(change.base_revision, editable.revision);
        assert.equal(options.headers['X-Scripter-Generation'], server.generation);
        editable.html = change.html;
        editable.revision++;
      }
      return Response.json(editable);
    }
    return Response.json({ detail: 'not_found' }, { status: 404 });
  };
  return {
    origin, editable, revoke() { canReadEditable = false; },
    readonly, set reachable(value) { reachable = value; },
    pauseSync() {
      syncDelay = new Promise(resolve => { releaseSync = resolve; });
      return () => { syncDelay = null; releaseSync(); };
    },
    get registration() { return registration; }, get confirmation() { return confirmation; }, get deletion() { return deletion; },
    set latest(tag) { release = tag; }
  };
}

async function run() {
  const profile = mkdtempSync(path.join(os.tmpdir(), 'scripter-desktop-test-'));
  process.env.ROMAN_TEST_DIR = profile;
  writeFileSync(path.join(profile, 'fenster.json'),
    JSON.stringify({ bounds: { x: 20, y: 30, width: 720, height: 560 }, maximized: false }));
  writeFileSync(path.join(profile, 'speicherorte.json'),
    JSON.stringify({ preferred: profile, access: { zoom: 110, textSize: 23, lineHeight: 1.9, letterSpacing: 0.4 }, writing: { theme: 'dark', font: 'Courier Prime' } }));
  const fixture = onlineFixture();
  app.setAppPath(path.resolve(__dirname, '..'));
  const smoke = new Promise((resolve, reject) => {
    const timeout = setTimeout(() => reject(new Error('Desktop startup timed out')), 45000);
    app.once('browser-window-created', (_event, window) => {
      const contents = window.webContents;
      contents.on('render-process-gone', (_gone, details) => reject(new Error(details.reason)));
      const js = code => contents.executeJavaScript(code);
      let delayOnlineScript = false;
      contents.session.webRequest.onBeforeRequest((request, done) => {
        if (delayOnlineScript && request.url.endsWith('/online-ui.js')) {
          delayOnlineScript = false;
          // Android can initialize the local project before the online script runs.
          setTimeout(() => done({}), 750);
        } else done({});
      });
      async function reload() {
        delayOnlineScript = true;
        const reopened = new Promise(resolve => contents.once('did-finish-load', resolve));
        contents.reload();
        await reopened;
        assert.equal(delayOnlineScript, false, 'Reload must exercise the late online startup');
      }
      const waitFor = async (expression) => {
        for (let attempt = 0; attempt < 80; attempt++) {
          if (await js(expression)) return;
          await delay(50);
        }
        assert.fail('Timed out waiting for ' + expression);
      };
      contents.once('did-finish-load', async () => {
        try {
          for (let attempt = 0; attempt < 100; attempt++) {
            if (await js("Boolean(document.querySelector('#chapter-list .chapter-row'))")) break;
            await delay(100);
          }
          assert.ok(await js("Boolean(document.querySelector('#chapter-list .chapter-row'))"));
          assert.equal(window.getBounds().width, 720);
          await waitFor("document.documentElement.dataset.theme === 'dark' && getComputedStyle(document.querySelector('#manuscript')).letterSpacing === '0.4px'");
          window.setBounds({ width: 690, height: 530 });
          await waitFor("innerWidth < 700 && document.querySelector('.workspace').scrollWidth <= document.querySelector('.workspace').clientWidth");
          await delay(350);
          assert.equal(JSON.parse(await fs.readFile(path.join(profile, 'fenster.json'), 'utf8')).bounds.width, 690);
          const original = await js("document.querySelector('#manuscript').textContent");
          assert.ok(original.length);
          const printed = [];
          ipcMain.removeHandler('publish');
          ipcMain.handle('publish', (_event, format, manuscript) => { printed.push({ format, manuscript }); return true; });
          ipcMain.removeHandler('spell');
          ipcMain.handle('spell', (_event, words) => words.filter(word => word.startsWith('Fehler')));
          ipcMain.removeHandler('suggest');
          ipcMain.handle('suggest', () => ['Korrektur']);
          await js(`(() => {
            const editor = document.querySelector('#manuscript');
            editor.innerHTML = '<p><span style="background-color:rgb(255,234,151)"><b>Fehlerwort</b></span> Fehlertext</p>';
            editor.dispatchEvent(new Event('input'));
            document.querySelector('#print').click();
          })()`);
          await waitFor("!printingChapter");
          assert.equal(printed.length, 1);
          const [{ format, manuscript }] = printed;
          assert.equal(format, 'print-chapter');
          const print = bookHtml(manuscript, manuscript.chapters, manuscript.settings, true, true);
          assert.match(print, /font: 23px\/1\.9 "Courier Prime"/);
          assert.match(print, /letter-spacing: 0\.4px/);
          assert.match(print, /background-color: rgb\(255, 234, 151\)/);
          assert.match(print, /<b>Fehlerwort<\/b>/);
          for (const modifier of ['ctrlKey', 'metaKey']) {
            await js(`document.dispatchEvent(new KeyboardEvent('keydown', { key: 'p', ${modifier}: true, cancelable: true }))`);
            await waitFor("!printingChapter");
          }
          assert.equal(printed.length, 3);
          await js("document.querySelector('#check-spelling').click()");
          await waitFor("document.querySelectorAll('#spell-result [data-spell]').length === 2");
          await js("document.querySelector('[data-spell=Fehlerwort]').click()");
          await waitFor("document.querySelector('#modal').open");
          await js("document.querySelector('#confirm-modal').click()");
          await waitFor("!document.querySelector('#modal').open");
          assert.equal(await js("document.querySelector('#spell-result button')?.textContent"), 'Fehlertext');
          await js("document.querySelector('#finish-spelling').click()");
          assert.equal(await js("document.querySelector('#spell-result').textContent"), '');
          await js(`(() => {
            const editor = document.querySelector('#manuscript');
            editor.textContent = ${JSON.stringify(original)};
            editor.dispatchEvent(new Event('input'));
          })()`);
          const online = await js(`(() => {
            document.querySelector('#project-menu').click();
            document.querySelector('#online-workspace').click();
            return document.querySelector('#online-dialog').open;
          })()`);
          assert.ok(online);
          for (let attempt = 0; attempt < 100; attempt++) {
            if (await js("Boolean(document.querySelector('#online-dialog input[name=email]'))")) break;
            await delay(100);
          }
          assert.ok(await js("Boolean(document.querySelector('#online-dialog input[name=email]'))"));
          const result = await js(`(async () => {
            const status = await window.desk.online('status');
            document.querySelector('#close-online').click();
            return status.account;
          })()`);
          assert.equal(result, null);
          for (let attempt = 0; attempt < 100; attempt++) {
            if (!await js("document.querySelector('#online-dialog').open")) break;
            await delay(100);
          }
          assert.equal(await js("document.querySelector('#online-dialog').open"), false);
          assert.equal(await js("document.querySelector('#manuscript').textContent"), original);
          await js(`(async () => {
            await window.desk.online('configure', { origin: ${JSON.stringify(fixture.origin)} });
            document.querySelector('#online-account').click();
          })()`);
          await waitFor("document.querySelector('#online-content [name=email]')");
          await js("Array.from(document.querySelectorAll('#online-content button')).find(button => button.textContent === 'Konto registrieren').click()");
          await waitFor("document.querySelector('#online-content [name=repeat]')");
          await js(`(() => {
            const form = document.querySelector('#online-content form');
            form.elements.email.value = 'signup@example.com';
            form.elements.name.value = 'Signup';
            for (const [password, score] of [['short', '1'], ['aNarrowChoice', '2'], ['Scripter Has A Fine Password!7', '3']]) {
              form.elements.password.value = password;
              form.elements.password.dispatchEvent(new Event('input', { bubbles: true }));
              if (form.querySelector('meter').value !== Number(score)) throw Error('Unexpected password strength');
            }
            form.elements.repeat.value = 'different password';
            form.requestSubmit();
          })()`);
          await waitFor("document.querySelector('#online-status').textContent.includes('stimmen nicht')");
          assert.equal(fixture.registration, undefined);
          await js(`(() => {
            const form = document.querySelector('#online-content form');
            form.elements.repeat.value = form.elements.password.value;
            form.requestSubmit();
          })()`);
          await waitFor("document.querySelector('#online-content [name=code]')");
          assert.deepEqual(fixture.registration, { email: 'signup@example.com', name: 'Signup', verification: 'code' });
          await js(`(() => {
            const form = document.querySelector('#online-content form');
            form.elements.code.value = '01234567';
            form.requestSubmit();
          })()`);
          await waitFor("document.querySelector('#online-content [name=email]')");
          assert.equal(fixture.confirmation.email, 'signup@example.com');
          assert.equal(fixture.confirmation.code, '01234567');
          assert.equal(fixture.confirmation.password, 'Scripter Has A Fine Password!7');
          await js("document.querySelector('#back-online').click()");
          await waitFor("!document.querySelector('#online-dialog').open");
          await js("checkForUpdates(true)");
          assert.ok(await js("document.querySelector('#modal-content').textContent.includes('aktuellen Stand')"));
          await js("document.querySelector('#back-modal').click()");
          fixture.latest = 'v9.8.7';
          await js("checkForUpdates(true)");
          assert.equal(await js("document.querySelector('#confirm-modal').textContent"), 'Jetzt aktualisieren');
          await js("document.querySelector('#skip-update').click()");
          await js("checkForUpdates()");
          assert.equal(await js("document.querySelector('#modal').open"), false);
          await js(`(async () => {
            await window.desk.online('login', { email: 'smoke@example.com', password: 'synthetic-only' });
            document.querySelector('#online-workspace').click();
          })()`);
          await waitFor("document.querySelector('#online-dialog .online-list button')?.textContent === 'Online smoke project'");
          await js("document.querySelector('#online-dialog .online-list button').click()");
          await waitFor("!document.querySelector('#online-editor-view').hidden && document.querySelector('#save-status').textContent === 'Online synchronisiert'");
          assert.ok(await js("!document.querySelector('#online-dialog').open && document.querySelector('#editor-view').hidden"));
          assert.equal(await js("document.querySelector('#project-menu .project-symbol').dataset.icon"), 'globe');
          await js("document.body.classList.add('mobile-app')");
          assert.ok(await js("getComputedStyle(document.querySelector('.saved')).display === 'flex'"));
          await js("document.body.classList.remove('mobile-app')");
          assert.equal(await js("document.querySelector('#online-account').closest('.online-sidebar').previousElementSibling.id"), 'add-chapter');
          assert.equal(await js("document.querySelector('#online-chapter-list .chapter-locked').disabled"), true);
          assert.equal(await js("document.querySelector('#online-chapter-list .chapter-readonly:last-child button').textContent"), '03Readable');
          await js("document.querySelector('#online-chapter-list .chapter-readonly:last-child button').click()");
          await waitFor("document.querySelector('.online-sheet-text')?.textContent === 'Read only'");
          assert.equal(await js("document.querySelector('.online-sheet-text').getAttribute('aria-readonly')"), 'true');
          assert.equal(await js("document.querySelector('#online-editor-view [data-command=bold]').disabled"), true);
          fixture.readonly.revision++;
          fixture.readonly.html = '<p>Updated while closed</p>';
          await reload();
          await waitFor("document.querySelector('.online-sheet-text')?.textContent === 'Updated while closed'");
          assert.equal(await js("document.querySelector('#online-chapter-list [aria-current]').textContent"), '03Readable');
          assert.ok(await js("!document.querySelector('#online-dialog').open"));
          await js("document.querySelector('#online-project-actions button:nth-last-child(2)').click()");
          await waitFor("document.querySelector('#online-dialog').open && document.querySelector('#online-content').textContent.includes('Konflikte')");
          const resumeSync = fixture.pauseSync();
          try {
            await js("Array.from(document.querySelectorAll('#online-content button')).find(button => button.textContent === 'Synchronisieren').click()");
            await waitFor("document.querySelector('#online-status').hasAttribute('data-syncing')");
            assert.ok(await js("document.querySelector('#online-dialog').open"));
          } finally { resumeSync(); }
          await waitFor("!document.querySelector('#online-status').hasAttribute('data-syncing')");
          assert.ok(await js("document.querySelector('#online-dialog').open"));
          await js("document.querySelector('#close-online').click()");
          await waitFor("!document.querySelector('#online-dialog').open && document.querySelector('#online-chapter-list [aria-current]').textContent === '03Readable'");
          fixture.reachable = false;
          await reload();
          await waitFor("document.querySelector('.online-sheet-text')?.textContent === 'Updated while closed'");
          assert.ok(await js("document.querySelector('#save-status').textContent.includes('Offline')"));
          fixture.reachable = true;
          await js("document.querySelector('#online-project-actions button').click()");
          await waitFor("document.querySelector('#save-status').textContent === 'Online synchronisiert'");
          await js("document.querySelector('#online-chapter-list button').click()");
          await waitFor("document.querySelector('.online-sheet-text')?.isContentEditable");
          await js(`(() => {
            const editor = document.querySelector('.online-sheet-text');
            editor.textContent = 'Synchronized from the writing workspace';
            editor.dispatchEvent(new Event('input', { bubbles: true }));
          })()`);
          await waitFor("document.querySelector('#save-status').textContent.includes('Entwurf')");
          await js("document.querySelector('#online-project-actions button').click()");
          await waitFor("document.querySelector('#save-status').textContent === 'Online synchronisiert'");
          assert.equal(fixture.editable.html, 'Synchronized from the writing workspace');
          fixture.revoke();
          await reload();
          await waitFor("document.querySelectorAll('#online-chapter-list .chapter-locked').length === 2 && document.querySelector('#online-content').getAttribute('aria-busy') === 'false'");
          assert.ok(await js("!document.querySelector('#online-chapter-list').textContent.includes('Editable')"));
          await js("document.querySelector('#online-project-actions button:last-child').click()");
          await waitFor("document.querySelector('#online-editor-view').hidden && !document.querySelector('#editor-view').hidden");
          assert.equal(await js("document.querySelector('#manuscript').textContent"), original);
          dialog.showSaveDialog = async () => ({ canceled: false, filePath: path.join(profile, 'new.scrpt') });
          await js(`(() => {
            state.accent = 'berry';
            state.settings.size = 17;
            document.querySelector('[data-project=new]').click();
            document.querySelector('#confirm-modal').click();
          })()`);
          await waitFor("state.title === 'new'");
          assert.equal(await js("state.settings.font"), 'Courier Prime');
          assert.equal(await js("state.settings.size"), 17);
          assert.equal(await js("state.accent"), 'berry');
          await fs.copyFile(path.join(profile, 'new.scrpt'), path.join(profile, 'Unopened.scrpt'));
          await js("document.querySelector('#local-projects').click()");
          await waitFor("document.querySelector('#online-title').textContent === 'Lokale Projekte' && document.querySelector('#online-content .online-list')");
          const localTitles = await js("Array.from(document.querySelectorAll('#online-content .online-list button'), button => button.textContent).sort()");
          assert.deepEqual(localTitles, ['Der letzte Sommer', 'Unopened', 'new']);
          assert.equal(await js("document.querySelector('#online-content [aria-current]').textContent"), 'new');
          assert.equal(await js("document.querySelectorAll('#project-options [data-project=save-as]').length"), 0);
          await js("Array.from(document.querySelectorAll('#online-content .online-list button')).find(button => button.textContent === 'Der letzte Sommer').click()");
          await waitFor("state.title === 'Der letzte Sommer' && !document.querySelector('#online-dialog').open");
          await js("document.querySelector('#local-projects').click()");
          await waitFor("Array.from(document.querySelectorAll('#online-content .online-list button')).some(button => button.textContent === 'new')");
          await js("Array.from(document.querySelectorAll('#online-content .online-list button')).find(button => button.textContent === 'new').click()");
          await waitFor("state.title === 'new' && !document.querySelector('#online-dialog').open");
          await js("document.querySelector('#online-account').click()");
          await waitFor("Array.from(document.querySelectorAll('#online-content button')).some(button => button.textContent === 'Konto löschen')");
          await js("Array.from(document.querySelectorAll('#online-content button')).find(button => button.textContent === 'Konto löschen').click()");
          await waitFor("document.querySelector('#online-content').textContent.includes('Online novel without successor')");
          await js(`(() => {
            const form = document.querySelector('#online-content form');
            form.elements.current.value = 'synthetic-only';
            form.requestSubmit();
          })()`);
          assert.equal(fixture.deletion, undefined);
          await js(`(() => {
            const form = document.querySelector('#online-content form');
            form.querySelector('input[type=checkbox]').checked = true;
            form.requestSubmit();
          })()`);
          await waitFor("document.querySelector('#online-status').textContent.includes('wurde gelöscht')");
          assert.deepEqual(fixture.deletion, { confirmation: 'f'.repeat(64), current: 'synthetic-only' });
          assert.equal(await js("state.title"), 'new');
          const invite = 'scripter://invite?server=' + encodeURIComponent(fixture.origin) + '#invite=' + 'i'.repeat(43);
          app.emit('open-url', { preventDefault() {} }, invite);
          await waitFor("document.querySelector('#online-content [name=repeat]')");
          assert.equal(await js("document.querySelector('#online-content [name=email]').value"), 'new-writer@example.com');
          assert.equal(await js("document.querySelector('#online-content [name=email]').readOnly"), true);
          console.log(`Scripter native smoke passed on ${process.platform} ${process.arch} (Electron ${process.versions.electron})`);
          resolve();
        } catch (error) { reject(error); }
        finally { clearTimeout(timeout); }
      });
    });
  });
  require('../main.cjs');
  await smoke;
}

run().then(() => app.exit(0), error => {
  console.error(error);
  app.exit(1);
});
