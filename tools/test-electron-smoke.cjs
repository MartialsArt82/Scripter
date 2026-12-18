'use strict';

const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const os = require('node:os');
const path = require('node:path');
const { app } = require('electron');
const { setTimeout: delay } = require('node:timers/promises');

async function run() {
  const profile = await fs.mkdtemp(path.join(os.tmpdir(), 'scripter-desktop-test-'));
  process.env.ROMAN_TEST_DIR = profile;
  app.setAppPath(path.resolve(__dirname, '..'));
  const smoke = new Promise((resolve, reject) => {
    const timeout = setTimeout(() => reject(new Error('Desktop startup timed out')), 45000);
    app.once('browser-window-created', (_event, window) => {
      const contents = window.webContents;
      contents.on('render-process-gone', (_gone, details) => reject(new Error(details.reason)));
      const js = code => contents.executeJavaScript(code);
      contents.once('did-finish-load', async () => {
        try {
          for (let attempt = 0; attempt < 100; attempt++) {
            if (await js("Boolean(document.querySelector('#chapter-list .chapter-row'))")) break;
            await delay(100);
          }
          assert.ok(await js("Boolean(document.querySelector('#chapter-list .chapter-row'))"));
          const original = await js("document.querySelector('#manuscript').textContent");
          assert.ok(original.length);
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
