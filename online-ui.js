'use strict';

(() => {
  const ui = scripterOnlineText;
  const { OnlineError, response, diskStore, accountKey, manuscript, ProjectSync, invitationCode } = scripterOnlineSync;
  const store = diskStore();
  const entry = $('#online-workspace');
  const dialog = $('#online-dialog');
  const panel = $('#online-content');
  const status = $('#online-status');
  const roleKeys = { owner: 'owner', author: 'writer', editor: 'editorRole', reader: 'reader' };
  const roles = Object.keys(roleKeys).slice(1);
  const levels = ['none', 'read', 'comment', 'edit'];
  const ceiling = { author: 3, editor: 2, reader: 1 };
  let profile, server, sync, project, chapter, subpage, pendingSave = Promise.resolve();
  let connected = false, busy = false, dirtyError = false, saveFailed = false;
  let index, projects = [], commands = new Map(), commandId = 0, lastEdit = 0, pendingWrites = 0;
  let uploadRetry;

  const bridge = (operation, args = {}) => window.desk.online(operation, args);
  const accountCache = () => accountKey(profile.origin, profile.account.id);
  const projectPath = () => '/projects/' + project.id;
  const chapterPath = id => projectPath() + '/chapters/' + id;
  const canManage = () => connected && project.role === 'owner';
  const canWrite = () => canManage() && index.lifecycle === 'active';
  const generation = () => index?.server.generation ?? server?.generation;
  const activeAccess = () => index.lifecycle === 'active';

  async function api(path, method = 'GET', body, epoch) {
    return response(await bridge('request', {
      route: '/v1' + path, method, ...(body !== undefined ? { body } : {}), ...(epoch ? { generation: epoch } : {})
    }));
  }

  function say(message, error = false) {
    status.dataset.error = String(error);
    const text = ui(message);
    if (status.textContent !== text) status.textContent = text;
  }

  function messageFor(error) {
    const code = error.message.replace(/^Error invoking remote method '[^']+': Error: /, '');
    const messages = {
      local_storage: 'localError', invalid_origin: 'invalidOrigin', invalid_link: 'invalidLink',
      invalid_credentials: 'signInAgain', sign_out_first: 'signOutFirst', chapter_not_cached: 'noCache',
      draft_exists: 'occupied', generation_changed: 'migration', server_changed: 'migration',
      invalid_or_expired_token: 'invalidLink', invalid_or_expired_invitation: 'invalidLink',
      invalid_input: 'invalidInput', invitation_required: 'invalidInput', file_limit: 'limit',
      online_unavailable: 'unavailable'
    };
    return messages[code] || ({ 400: 'invalidInput', 401: 'signInAgain', 403: 'permission', 404: 'permission',
      409: 'stale', 413: 'limit', 415: 'invalidInput', 422: 'invalidInput', 429: 'rate', 507: 'limit' })[error.status] || 'unavailable';
  }

  function isNetwork(error) {
    return error.status === undefined || error.status === 503;
  }

  async function task(action, quiet = false) {
    if (busy) return;
    busy = true;
    panel.inert = true;
    panel.setAttribute('aria-busy', 'true');
    if (!quiet) status.textContent = '';
    try {
      await pendingSave;
      if (saveFailed) throw new Error('local_storage');
      await action();
    } catch (error) {
      if (error.status === 401) {
        profile = await bridge('status').catch(() => ({ ...profile, account: null }));
        sync = project = chapter = index = server = null;
        projects = [];
        if (profile.account) showProjects();
        else showAccount();
      } else if (project && (error.status === 403 || error.status === 404) && subpage === 'project-sync') {
        await sync.revokeProjection();
        chapter = index = null;
        await showDraftsOnly();
      }
      say(messageFor(error), true);
    } finally {
      panel.inert = false;
      panel.setAttribute('aria-busy', 'false');
      busy = false;
    }
  }

  function template(html, page) {
    panel.innerHTML = html;
    subpage = page;
    panel.scrollTop = 0;
  }
  function bind(action) {
    const id = String(++commandId);
    commands.set(id, action);
    return id;
  }
  function button(key, action, attrs = '', literal = false) {
    return '<button type="button" class="secondary" data-online-action="' + bind(action) + '" ' + attrs + '>' +
      esc(literal ? key : ui(key)) + '</button>';
  }
  function controls(...buttons) { return '<div class="online-actions">' + buttons.join('') + '</div>'; }
  function field(key, control) { return '<label class="online-field"><span>' + esc(ui(key)) + '</span>' + control + '</label>'; }
  function input(name, value = '', attributes = '') {
    return '<input name="' + name + '" value="' + esc(value) + '" ' + attributes + '>';
  }
  function textarea(name, value = '', attributes = '') {
    return '<textarea name="' + name + '" ' + attributes + '>' + esc(value) + '</textarea>';
  }
  function select(name, options, value) {
    return '<select name="' + name + '">' + options.map(([key, label]) =>
      '<option value="' + esc(key) + '"' + (String(value) === String(key) ? ' selected' : '') + '>' + esc(ui(label)) + '</option>').join('') + '</select>';
  }
  function form(key, fields, action) {
    return '<form data-online-action="' + bind(action) + '" class="online-form">' + fields +
      '<button class="primary" type="submit">' + esc(ui(key)) + '</button></form>';
  }
  function section(key, content, open = false) {
    return '<details class="online-section"' + (open ? ' open' : '') + '><summary>' + esc(ui(key)) + '</summary>' + content + '</details>';
  }
  function heading(key) { return '<h3>' + esc(ui(key)) + '</h3>'; }
  function email(name = 'email', required = true) {
    return input(name, '', 'type="email" autocomplete="email" maxlength="254"' + (required ? ' required' : ''));
  }
  function password(name = 'password', fresh = false) {
    return input(name, '', 'type="password" maxlength="256" required autocomplete="' +
      (fresh ? 'new-password" minlength="12"' : 'current-password"'));
  }
  function link(name, optional = false) {
    return input(name, '', 'maxlength="1024" autocomplete="off" spellcheck="false"' + (optional ? '' : ' required'));
  }
  const token = (data, name, purpose = name) => invitationCode(data.get(name) || '', profile.origin, purpose);

  async function showAccount() {
    commands = new Map();
    const account = profile.account;
    const originForm = form('save', field('server', input('origin', profile.origin, 'type="url" required maxlength="250"')),
      async data => {
        await bridge('configure', { origin: data.get('origin') });
        profile = await bridge('status');
        server = null;
        uploadRetry = null;
        await showAccount();
        say('saved');
      });
    if (account) {
      template(controls(button('back', showProjects)) + '<p>' + esc(account.name) + '</p>' + originForm +
        (!profile.durable ? '<p>' + esc(ui('sessionOnly')) + '</p>' : '') +
        section('changePassword', form('changePassword', field('password', password('current')) + field('newPassword', password('password', true)),
          async data => {
            response(await bridge('password', Object.fromEntries(data)));
            await clearIdentity();
            say('saved');
          })) + controls(button('signOut', () => signOut(false)), button('signOutAll', () => signOut(true)),
          button('forget', async () => { await bridge('forget'); await clearIdentity(); })), 'account');
      return;
    }
    const signIn = form('signIn', field('email', email()) + field('password', password()), async data => {
      response(await bridge('login', Object.fromEntries(data)));
      await start();
    });
    const registration = form('register', field('email', email()) + field('name', input('name', '', 'required maxlength="180"')) +
      field('inviteOptional', link('invitation', true)), async data => {
      await api('/auth/register', 'POST', { email: data.get('email'), name: data.get('name'),
        ...(data.get('invitation') ? { invitation: token(data, 'invitation', 'invite') } : {}) });
      say('mailSent');
    });
    const verify = form('verify', field('link', link('verify')) + field('name', input('name', '', 'maxlength="180"')) +
      field('newPassword', password('password', true)), async data => {
      await api('/auth/verify', 'POST', { token: token(data, 'verify'), password: data.get('password'),
        ...(data.get('name') ? { name: data.get('name') } : {}) });
      await showAccount();
      say('saved');
    });
    const emailAction = (key, endpoint) => form(key, field('email', email()), async data => {
      await api(endpoint, 'POST', { email: data.get('email') });
      say('mailSent');
    });
    const reset = form('reset', field('link', link('reset')) + field('newPassword', password('password', true)), async data => {
      await api('/auth/reset', 'POST', { token: token(data, 'reset'), password: data.get('password') });
      await showAccount();
      say('saved');
    });
    template(signIn + section('server', originForm) + section('register', registration) +
      section('verify', verify + emailAction('resend', '/auth/verify/request')) +
      section('reset', emailAction('resetRequest', '/auth/reset/request') + reset), 'account');
  }

  async function clearIdentity() {
    profile = await bridge('status');
    connected = false;
    projects = [];
    index = project = chapter = sync = server = null;
    uploadRetry = null;
    await showAccount();
  }
  async function signOut(all) {
    try { await bridge('logout', { all }); }
    finally { await clearIdentity(); }
  }

  async function start() {
    profile = await bridge('status');
    if (!profile.account) return showAccount();
    await loadProjects();
    showProjects();
  }

  async function loadProjects() {
    const key = accountCache();
    try {
      const known = await store.get(key);
      const identity = await api('/server');
      const list = await api('/projects?include_deleted=true');
      connected = true;
      server = identity;
      // Keep references to prior drafts when membership or the server projection disappears.
      const retained = known?.server.id === identity.id ? [...(known.retained || []), ...known.projects] : [];
      const removed = Array.from(new Map(retained.map(item => [item.id, item])).values())
        .filter(item => !list.some(visible => visible.id === item.id));
      for (const item of removed) {
        await new ProjectSync(store, identity, profile.account.id, item.id, api).revokeProjection();
      }
      projects = list;
      await store.put(key, { server, projects, retained: removed });
    } catch (error) {
      if (!isNetwork(error)) throw error;
      const cached = await store.get(key);
      connected = false;
      server = cached?.server;
      projects = cached?.projects || [];
      say('offline');
    }
  }

  function showProjects() {
    commands = new Map();
    project = sync = index = chapter = null;
    const rows = projects.map(item => '<li>' + button(item.title, () => openProject(item), '', true) +
      '<span>' + esc(ui(item.lifecycle === 'active' ? roleKeys[item.role] : item.lifecycle)) + '</span></li>');
    const create = form('newProject', field('title', input('title', '', 'required maxlength="180"')) +
      field('author', input('author', '', 'maxlength="180"')), async data => {
      const created = await api('/projects', 'POST', Object.fromEntries(data), server.generation);
      await loadProjects();
      await openProject(projects.find(item => item.id === created.id));
    });
    const accept = form('accept', field('link', link('invite')), async data => {
      await api('/invites/accept', 'POST', { token: token(data, 'invite') }, server.generation);
      await loadProjects();
      showProjects();
      say('saved');
    });
    template(controls(button('sync', async () => { await loadProjects(); showProjects(); }),
      button('drafts', allDrafts), button('account', showAccount)) +
      (rows.length ? '<ul class="online-list">' + rows.join('') + '</ul>' : '<p>' + esc(ui('noProjects')) + '</p>') +
      (connected ? section('newProject', create) + section('accept', accept) + controls(button('import', importProject)) : ''), 'projects');
  }

  async function importProject() {
    if (uploadRetry?.generation !== server.generation || uploadRetry?.origin !== profile.origin) {
      uploadRetry = { origin: profile.origin, generation: server.generation, operation: crypto.randomUUID() };
    }
    let result;
    try {
      result = response(await bridge('upload', { operation: uploadRetry.operation, generation: uploadRetry.generation }));
    } catch (error) {
      if (error.status === 409 && error.message === 'operation_reused') uploadRetry = null;
      throw error;
    }
    if (result === null) return;
    uploadRetry = null;
    await loadProjects();
    await openProject(projects.find(item => item.id === result.id));
  }

  async function openProject(item, selected) {
    chapter = null;
    project = item;
    sync = new ProjectSync(store, server, profile.account.id, project.id, api);
    if (project.lifecycle === 'deleted') return showSettings();
    await refreshProject(selected);
  }

  async function refreshProject(selected) {
    if (!sync || !project) return;
    subpage = 'project-sync';
    const current = selected ?? chapter?.item.id;
    try {
      index = await sync.sync();
      connected = true;
      server = index.server;
      project = { ...project, title: index.title, role: index.role, lifecycle: index.lifecycle };
    } catch (error) {
      if (!isNetwork(error)) throw error;
      connected = false;
      index = await sync.cached();
      if (!index) throw error;
      say('offline');
    }
    const wanted = index.chapters.find(item => item.id === current)?.id ?? index.chapters[0]?.id;
    if (wanted) {
      try { await openChapter(wanted); }
      catch (error) {
        if (error.message !== 'chapter_not_cached') throw error;
        chapter = null;
        drawProject();
        say('noCache', true);
      }
    } else {
      chapter = null;
      drawProject();
      if (connected) say('synced');
    }
  }

  function navigation(current) {
    return controls(button('back', async () => { await loadProjects(); showProjects(); }),
      button('sync', () => refreshProject()),
      button('drafts', showDrafts),
      ...(index && connected ? [button('board', showBoard), button('materials', showMaterials),
        button('export', async () => {
          if (await download({ project: project.id })) say('saved');
        })] : []),
      ...(canManage() ? [button('settings', showSettings)] : [])) +
      '<h3>' + esc(project.title) + '</h3>' +
      (project.lifecycle !== 'active' ? '<p>' + esc(ui(project.lifecycle)) + '</p>' : '') +
      (current ? '<p>' + esc(ui(current)) + '</p>' : '');
  }

  async function download(args) {
    const result = await bridge('download', args);
    if (result === null) return false;
    response(result);
    return true;
  }

  async function openChapter(id) {
    const found = await sync.load(index, id, connected);
    chapter = found;
    lastEdit = 0;
    if (connected) {
      const path = chapterPath(id);
      const [comments, presence] = await Promise.all([
        api(path + '/comments'), api(path + '/presence').catch(() => [])
      ]);
      chapter.comments = comments.comments;
      chapter.presence = presence;
    }
    drawProject();
    if (found.draft?.issue) say('stale', true);
    else if (!connected) say('offline');
    else if (found.draft) say('savedLocal');
    else say('synced');
  }

  function projectButtons() {
    return (canWrite() ? button('newChapter', () => chapterForm()) : '') +
      (chapter?.level === 3 && connected ? button('history', showHistory) : '');
  }

  function drawProject() {
    commands = new Map();
    const current = chapter?.item.id;
    const rows = index.chapters.map(item =>
      '<li>' + button(item.title, () => openChapter(item.id), item.id === current ? 'aria-current="true"' : '', true) + '</li>');
    const chapters = '<div class="online-chapters"><h4>' + esc(ui('chapters')) + '</h4>' +
      '<ul class="online-list">' + rows.join('') + '</ul>' + controls(projectButtons()) + '</div>';
    let content = '<p>' + esc(ui('noChapters')) + '</p>';
    if (chapter) {
      const writable = chapter.level === 3 && activeAccess();
      const value = chapter.draft?.content ?? manuscript(chapter.item);
      const writers = (chapter.presence || []).filter(person => person.id !== profile.account.id);
      content = '<div class="online-manuscript"><p class="online-presence" data-online-presence' +
        (writers.length ? '>' + esc(ui('activeWriters') + ' · ' + writers.map(person => person.name).join(', ')) : ' hidden>') + '</p>' +
        field('title', input('title', value.title,
        'data-online-writing maxlength="180"' + (writable ? '' : ' readonly'))) +
        '<div class="online-fields">' +
        field('intent', input('intent', value.intent, 'data-online-writing maxlength="4000"' + (writable ? '' : ' readonly'))) +
        field('goal', input('goal', value.goal, 'data-online-writing type="number" min="0" max="10000000"' + (writable ? '' : ' readonly'))) +
        '</div>' + (writable ? controls(...['bold', 'italic', 'underline'].map(key =>
          '<button type="button" class="secondary" data-online-format="' + key + '">' + esc(ui(key)) + '</button>')) : '') +
        '<div class="online-editor" data-online-writing aria-label="' + esc(ui('manuscript')) + '" role="textbox" aria-multiline="true" ' +
        (writable ? 'contenteditable="true"' : 'aria-readonly="true" tabindex="0"') + '>' + sanitize(value.html, true) + '</div>' +
        (connected ? commentsMarkup() : '') + '</div>';
    }
    template(navigation() + '<div class="online-project">' + chapters + content + '</div>', 'chapter');
  }

  function stageWriting() {
    if (!chapter || chapter.level !== 3 || !activeAccess()) return;
    const editable = panel.querySelector('.online-editor');
    if (!editable) return;
    const content = {
      title: panel.querySelector('[name="title"]').value,
      html: sanitize(editable.innerHTML, true),
      intent: panel.querySelector('[name="intent"]').value,
      goal: Math.min(10000000, Math.max(0, Math.floor(Number(panel.querySelector('[name="goal"]').value) || 0)))
    };
    const journal = sync.journal, epoch = index.server.generation, base = chapter.item;
    lastEdit = Date.now();
    pendingWrites++;
    const save = journal.save(epoch, base.id, base, content);
    pendingSave = save.then(() => {
      saveFailed = false;
      dirtyError = false;
      if (dialog.open) say('savedLocal');
    }, () => {
      saveFailed = true;
      dirtyError = true;
      if (dialog.open) say('localError', true);
    }).finally(() => pendingWrites--);
  }

  async function chapterForm() {
    commands = new Map();
    template(navigation() + form('newChapter', field('title', input('title', '', 'maxlength="180" required')) +
      field('intent', input('intent', '', 'maxlength="4000"')) +
      field('goal', input('goal', '1500', 'type="number" min="0" max="10000000" required')),
    async data => {
      const result = await api(projectPath() + '/chapters', 'POST', {
        title: data.get('title'), intent: data.get('intent'), goal: Number(data.get('goal')), id: crypto.randomUUID()
      }, generation());
      await refreshProject(result.id);
    }), 'newChapter');
  }

  function commentsMarkup() {
    const comments = chapter.comments ?? [];
    const canComment = chapter.level >= 2 && activeAccess();
    const id = chapter.item.id, path = chapterPath(id);
    const entries = comments.map(item => {
      if (item.deleted && !comments.some(reply => reply.parent === item.id && !reply.deleted)) return '';
      const permissions = canComment && !item.deleted && (item.author === profile.account.id || project.role === 'owner');
      return '<li class="' + (item.parent ? 'online-reply' : '') + '"><strong>' + esc(item.author_name) + '</strong> ' +
        '<time>' + esc(new Date(item.created * 1000).toLocaleString(document.documentElement.lang)) + '</time>' +
        (item.deleted ? '<p>' + esc(ui('deleted')) + '</p>' : (item.quote ? '<blockquote>' + esc(item.quote) + '</blockquote>' : '') +
        '<p>' + esc(item.body) + '</p>' + (item.resolved ? '<small>' + esc(ui('resolved')) + '</small>' : '')) +
        controls(...(canComment && !item.parent && !item.deleted ? [button('reply', () => commentForm(id, { parent: item.id }))] : []),
          ...(permissions ? [button('edit', () => commentForm(id, item)), button('delete', () => confirmInProject('delete', async () => {
            await api(path + '/comments/' + item.id + '?base_revision=' + item.revision, 'DELETE', undefined, generation());
            await refreshProject(id);
          }))] : [])) + '</li>';
    });
    return section('comments', (canComment ? controls(button('newComment', () => commentForm(id, {
      quote: getSelection()?.toString().slice(0, 400) || ''
    }))) : '') + '<ul class="online-comments">' + entries.join('') + '</ul>', true);
  }

  function commentForm(id, existing) {
    commands = new Map();
    template(navigation('comments') + form(existing.id ? 'save' : existing.parent ? 'reply' : 'newComment',
      field('quote', input('quote', existing.quote || '', 'maxlength="400"')) +
      field('noteBody', textarea('body', existing.body || '', 'required maxlength="4000"')) +
      (existing.id ? field('resolved', '<input type="checkbox" name="resolved"' + (existing.resolved ? ' checked' : '') + '>') : ''),
    async data => {
      const body = { body: data.get('body'), quote: data.get('quote'),
        color: existing.color || 'yellow', resolved: data.has('resolved') };
      if (existing.id) body.base_revision = existing.revision;
      else Object.assign(body, { id: crypto.randomUUID(), ...(existing.parent ? { parent: existing.parent } : {}) });
      await api(chapterPath(id) + '/comments' + (existing.id ? '/' + existing.id : ''),
        existing.id ? 'PUT' : 'POST', body, generation());
      await refreshProject(id);
    }), 'comment');
  }

  function confirmInProject(key, action) {
    commands = new Map();
    template(navigation() + heading('confirmation') + controls(button(key, action)), 'confirm');
  }

  async function showHistory() {
    const id = chapter.item.id;
    const base = chapter.item.revision;
    const path = chapterPath(id) + '/history';
    const revisions = await api(path);
    commands = new Map();
    template(navigation('history') + '<ul class="online-list">' + revisions.map(item => '<li>' +
      button('' + item.revision, async () => {
        const version = await api(path + '?revision=' + item.revision);
        commands = new Map();
        template(navigation('history') + '<h4>' + esc(version.title) + '</h4>' +
          '<div class="online-version">' + sanitize(version.html, true) + '</div>' +
          (activeAccess() ? controls(button('restore', () => confirmInProject('restore', async () => {
            const drafts = await sync.journal.list();
            if (drafts.some(copy => copy.chapter === id && copy.generation === generation())) throw new Error('draft_exists');
            await api(path + '/' + item.revision + '/restore', 'POST', { base_revision: base, operation: crypto.randomUUID() }, generation());
            await refreshProject(id);
          }))) : ''), 'revision');
      }, '', true) + '<time>' + esc(new Date(item.created * 1000).toLocaleString(document.documentElement.lang)) + '</time></li>').join('') +
      '</ul>', 'history');
  }

  async function showSettings() {
    const details = await api(projectPath());
    commands = new Map();
    const prefix = projectPath(), epoch = generation();
    const deleted = details.lifecycle === 'deleted';
    const archived = details.lifecycle === 'archived';
    const active = !deleted && !archived;
    const lifecycle = deleted
      ? confirmProject('restore', data => changeProject(prefix + '/restore', 'POST', data, epoch), details)
      : controls(button(archived ? 'unarchive' : 'archive', async () => {
        await api(prefix + '/archive', 'PUT', { base_revision: details.revision, archived: !archived }, epoch);
        project.lifecycle = archived ? 'active' : 'archived';
        await refreshProject();
      })) + (archived ? confirmProject('delete', data => changeProject(prefix, 'DELETE', data, epoch), details) : '');
    if (deleted) {
      template(navigation('settings') + lifecycle, 'settings');
      return;
    }
    const meta = active ? form('save', field('title', input('title', details.title, 'maxlength="180" required')) +
      field('author', input('author', details.author, 'maxlength="180"')) +
      field('category', literalSelect('category', Object.entries(appearance.categories)
        .map(([key, item]) => [key, t(item.label)]), details.category)) +
      field('accent', literalSelect('accent', Object.entries(appearance.colors)
        .map(([key, item]) => [key, t(item.label)]), details.accent)),
    async data => {
      await api(prefix, 'PATCH', { ...Object.fromEntries(data), base_revision: details.revision }, epoch);
      await refreshProject();
    }) : '';
    if (active && !index) index = await sync.pull();
    const list = index?.chapters ?? [];
    const chapterRows = list.map((item, position) => '<li><span>' + esc(item.title) + '</span>' +
      (active ? controls(...(position > 0 ? [button('earlier', () => moveOnlineChapter(list, position, position - 1))] : []),
        ...(position < list.length - 1 ? [button('later', () => moveOnlineChapter(list, position, position + 1))] : []),
        button('delete', () => confirmInProject('delete', async () => {
          await api(chapterPath(item.id) + '?base_revision=' + item.revision, 'DELETE', undefined, epoch);
          await refreshProject();
        }))) : '') + '</li>').join('');
    const removed = active ? await api(prefix + '/deleted-chapters') : [];
    const restoreRows = removed.map(item => '<li><span>' + esc(item.title) + '</span>' +
      button('restore', async () => {
        await api(chapterPath(item.id) + '/restore', 'POST', { base_revision: item.revision, operation: crypto.randomUUID() }, epoch);
        await refreshProject(item.id);
      }) + '</li>').join('');
    template(navigation('settings') + meta + lifecycle + controls(button('members', showMembers), button('inviteLinks', showInvitations)) +
      section('chapters', controls(...(active ? [button('newChapter', chapterForm)] : [])) +
        '<ul class="online-list">' + chapterRows + '</ul>' +
        (restoreRows ? heading('deleted') + '<ul class="online-list">' + restoreRows + '</ul>' : '')), 'settings');
  }

  function confirmProject(key, action, details) {
    return section(key, form(key, field('confirmTitle', input('confirm_title', '', 'required maxlength="180"')),
      data => action({ base_revision: details.revision, confirm_title: data.get('confirm_title') })));
  }

  async function changeProject(path, method, data, epoch) {
    await api(path, method, data, epoch);
    await loadProjects();
    showProjects();
  }

  async function moveOnlineChapter(chapters, source, target) {
    const ordered = chapters.map(item => item.id);
    ordered.splice(target, 0, ordered.splice(source, 1)[0]);
    await api(projectPath() + '/chapter-order', 'PUT',
      { chapters: ordered, base_revision: index.order_revision }, generation());
    await refreshProject();
  }

  async function showMembers() {
    const path = projectPath();
    const members = await api(path + '/members');
    const rights = await api(path + '/rights');
    const epoch = generation();
    commands = new Map();
    template(navigation('members') + '<ul class="online-list">' + members.map(member =>
      '<li><div><strong>' + esc(member.name) + '</strong> <small>' + esc(member.email) + '</small></div><span>' +
      esc(ui(roleKeys[member.role])) + '</span>' + (member.role !== 'owner' ? controls(
        button('rights', () => memberRights(member, rights)),
        button('removeMember', () => confirmInProject('removeMember', async () => {
          await api(path + '/members/' + member.id, 'DELETE', undefined, epoch);
          await showMembers();
        }))
      ) : '') + '</li>').join('') + '</ul>', 'members');
  }

  function memberRights(member, rights) {
    commands = new Map();
    const path = projectPath() + '/members/' + member.id, epoch = generation();
    const options = levels.slice(0, ceiling[member.role] + 1).map(level => [level, level]);
    const changes = canWrite() ? form('save', field('members', select('role', roles.map(role => [role, roleKeys[role]]), member.role)),
      async data => {
        await api(path, 'PATCH', { role: data.get('role') }, epoch);
        await showMembers();
      }) : '';
    const defaults = form('save', field('defaultRight', select('level', [['', 'roleMaximum'], ...options], levels[member.default_level] ?? '')),
      async data => {
        await api(path + '/default-right', 'PUT', { level: data.get('level') || null }, epoch);
        await showMembers();
      });
    const chapterRights = canWrite() ? index.chapters.map(item => {
      const explicit = rights.find(right => right.account === member.id && right.chapter === item.id)?.level || '';
      return '<div class="online-card"><strong>' + esc(item.title) + '</strong>' +
        form('save', field('rights', select('level', [['', 'inherited'], ...options], explicit)), async data => {
          await api(chapterPath(item.id) + '/rights/' + member.id, 'PUT', { level: data.get('level') || null }, epoch);
          const refreshed = await api(projectPath() + '/rights');
          memberRights(member, refreshed);
        }) + '</div>';
    }).join('') : '';
    template(navigation('rights') + controls(button('members', showMembers)) + '<h4>' + esc(member.name) + '</h4>' +
      changes + defaults + chapterRights, 'rights');
  }

  async function showInvitations() {
    const path = projectPath() + '/invites', epoch = generation();
    const invited = await api(path);
    commands = new Map();
    const inviteForm = canWrite() ? form('invite',
      field('optionalEmail', email('email', false)) +
      field('members', select('role', roles.map(role => [role, roleKeys[role]]), 'reader')) +
      field('scope', select('chapter_scope', [['none', 'none'], ['all', 'all'], ['selected', 'selected']], 'none')) +
      '<div data-online-invite="all" hidden>' + field('defaultRight', select('initial_access',
        [['', 'roleMaximum'], ...levels.map(level => [level, level])], '')) + '</div>' +
      '<div data-online-invite="selected" hidden>' + (index.chapters.length ? index.chapters.map(item =>
        '<label class="online-field"><span>' + esc(item.title) + '</span>' +
        select('chapter_' + item.id, levels.map(level => [level, level]), 'none') + '</label>').join('') :
        '<p>' + esc(ui('noChapters')) + '</p>') + '</div>',
    async data => {
      const role = data.get('role'), scope = data.get('chapter_scope');
      const body = { role, chapter_scope: scope, ...(data.get('email') ? { email: data.get('email') } : {}) };
      if (scope === 'all' && data.get('initial_access')) body.initial_access = data.get('initial_access');
      if (scope === 'selected') {
        body.chapters = Object.fromEntries(index.chapters.map(item => [item.id, data.get('chapter_' + item.id)])
          .filter(([, level]) => level && level !== 'none'));
        if (!Object.keys(body.chapters).length) throw new OnlineError(400, 'invalid_input');
      }
      const result = await api(path, 'POST', body, epoch);
      showInvitationLink(result.link);
    }) : '';
    const rows = invited.map(item => '<li><span>' + esc(item.email || ui(roleKeys[item.role])) + '</span><time>' +
      esc(new Date(item.expires * 1000).toLocaleString(document.documentElement.lang)) + '</time>' +
      controls(...(canWrite() ? [button('rotate', () => confirmInProject('rotate', async () => {
        const updated = await api(path + '/' + item.id + '/rotate', 'POST', undefined, epoch);
        showInvitationLink(updated.link);
      }))] : []), button('revoke', () => confirmInProject('revoke', async () => {
        await api(path + '/' + item.id, 'DELETE', undefined, epoch);
        await showInvitations();
      }))) + '</li>').join('');
    template(navigation('inviteLinks') + inviteForm + '<ul class="online-list">' + rows + '</ul>', 'invitations');
  }

  function showInvitationLink(value) {
    commands = new Map();
    template(navigation('inviteLinks') + field('link', input('created_link', value, 'readonly')) +
      controls(button('copy', async () => { await window.desk.copy(value); say('copied'); }),
        button('back', showInvitations)), 'inviteLink');
  }

  async function allDrafts() {
    commands = new Map();
    const known = await store.get(accountCache());
    let rows = '';
    if (known) {
      for (const item of [...known.projects, ...known.retained]) {
        const notebook = new ProjectSync(store, known.server, profile.account.id, item.id, api);
        if (!(await notebook.journal.list()).length) continue;
        rows += '<li>' + button(item.title, () => {
          server = known.server;
          chapter = index = null;
          project = item;
          sync = notebook;
          return showDraftsOnly();
        }, '', true) + '</li>';
      }
    }
    template(controls(button('back', showProjects)) + heading('drafts') +
      (rows ? '<ul class="online-list">' + rows + '</ul>' : '<p>' + esc(ui('noDrafts')) + '</p>'), 'allDrafts');
  }

  async function showDraftsOnly() { return showDrafts(false); }

  async function showDrafts(fromProject = true) {
    const drafts = await sync.journal.list();
    const currentChapter = chapter;
    let remote = [];
    if (fromProject && connected && currentChapter?.level === 3) {
      remote = await api(chapterPath(currentChapter.item.id) + '/conflicts');
    }
    const epoch = generation();
    commands = new Map();
    const rows = drafts.map(draft => '<li><div><strong>' + esc(draft.content.title) + '</strong><br><span>' +
      esc(ui(draft.generation !== epoch ? 'recovery' : draft.issue ? 'conflict' : 'localDraft')) + '</span></div>' +
      controls(button('compare', () => compareDraft(draft, fromProject)), button('discard', () => confirmInProject('discard', async () => {
        await sync.journal.remove(draft.key);
        if (fromProject) await refreshProject();
        else await showDraftsOnly();
      }))) + '</li>');
    const known = new Set(drafts.map(draft => draft.issue?.id).filter(Boolean));
    const serverRows = remote.filter(item => !known.has(item.id)).map(item => '<li><span>' + esc(item.title ||
      new Date(item.created * 1000).toLocaleString(document.documentElement.lang)) + '</span>' +
      controls(button('compare', () => compareDraft({
        chapter: currentChapter.item.id, generation: epoch, content: manuscript(item.payload ?? item), remoteId: item.id
      }, true)), button('discard', () => confirmInProject('discard', async () => {
        await api(chapterPath(currentChapter.item.id) + '/conflicts/' + item.id, 'DELETE', undefined, epoch);
        await showDrafts();
      }))) + '</li>');
    const menu = fromProject ? navigation('drafts') : controls(button('back', allDrafts));
    template(menu + (!rows.length && !serverRows.length ? '<p>' + esc(ui('noDrafts')) + '</p>' :
      '<ul class="online-list">' + rows.join('') + '</ul>' +
      (serverRows.length ? heading('conflict') + '<ul class="online-list">' + serverRows.join('') + '</ul>' : '')), 'drafts');
  }

  async function compareDraft(draft, fromProject) {
    let current, visible;
    if (connected && project.lifecycle !== 'deleted') {
      try {
        index = await sync.pull();
        visible = index.chapters.find(item => item.id === draft.chapter);
        if (visible) current = (await sync.load(index, draft.chapter)).item;
      } catch (error) {
        if (error.status !== 403 && error.status !== 404 && !isNetwork(error)) throw error;
      }
    }
    const incoming = current ? '<section><h4>' + esc(ui('current')) + '</h4><h5>' + esc(current.title) +
      '</h5><div class="online-version">' + sanitize(current.html, true) + '</div></section>' : '';
    commands = new Map();
    const view = '<div class="online-compare"><section><h4>' + esc(ui('localDraft')) + '</h4><h5>' + esc(draft.content.title) +
      '</h5><div class="online-version">' + sanitize(draft.content.html, true) + '</div></section>' + incoming + '</div>';
    const merge = current && visible.level === 3 && activeAccess() ? section('applyDraft', form('applyDraft',
      field('title', input('title', draft.content.title, 'maxlength="180"')) +
      field('intent', input('intent', draft.content.intent, 'maxlength="4000"')) +
      field('goal', input('goal', draft.content.goal, 'type="number" min="0" max="10000000" required')) +
      '<div class="online-editor" data-online-merge contenteditable="true" role="textbox" aria-multiline="true" aria-label="' +
      esc(ui('manuscript')) + '">' + sanitize(draft.content.html, true) + '</div>',
    async data => {
      const content = { title: data.get('title'), intent: data.get('intent'), goal: Number(data.get('goal')),
        html: sanitize(panel.querySelector('[data-online-merge]').innerHTML, true) };
      await sync.journal.rebase(draft.key, index.server.generation, draft.chapter, current, content);
      await openChapter(draft.chapter);
    })) : '';
    template(controls(button('back', () => showDrafts(fromProject)), button('copy', async () => {
      const text = document.createElement('div');
      text.innerHTML = sanitize(draft.content.html);
      await window.desk.copy(draft.content.title + '\n\n' + text.innerText);
      say('copied');
    })) + view + merge, 'compare');
  }

  async function showBoard() {
    const path = projectPath() + '/board';
    const board = await api(path);
    commands = new Map();
    const notes = new Map(board.notes.map(note => [note.id, note]));
    const editable = canWrite();
    const noteList = board.notes.map(note =>
      '<li class="online-note"><strong>' + esc(note.title) + '</strong><small>' + esc(note.when) + '</small><p>' + esc(note.body) + '</p>' +
      (editable ? controls(button('edit', () => editNote(board, note)), button('delete', () => confirmInProject('delete', async () => {
        await writeBoard(board, board.notes.filter(item => item.id !== note.id),
          board.links.filter(link => link.from !== note.id && link.to !== note.id));
      }))) : '') + '</li>');
    const links = board.links.map(link => '<li><span>' + esc(notes.get(link.from)?.title) + ' → ' + esc(notes.get(link.to)?.title) + '</span>' +
      (editable ? button('delete', () => confirmInProject('delete', () => writeBoard(board, board.notes,
        board.links.filter(item => item.id !== link.id)))) : '') + '</li>');
    const choices = board.notes.map(item => [item.id, item.title]);
    const linksForm = editable && choices.length >= 2 ? form('linkNotes',
      field('linkFrom', literalSelect('from', choices)) + field('linkTo', literalSelect('to', choices, choices[1][0])),
    async data => {
      await writeBoard(board, board.notes, [...board.links,
        { id: crypto.randomUUID(), from: data.get('from'), to: data.get('to'), color: 'green' }]);
    }) : '';
    template(navigation('board') + (editable ? controls(button('newNote', () => editNote(board))) : '') +
      '<ul class="online-board">' + noteList.join('') + '</ul>' +
      section('links', '<ul class="online-list">' + links.join('') + '</ul>' + linksForm), 'board');
  }

  function literalSelect(name, options, value) {
    return '<select name="' + name + '">' + options.map(([key, label]) =>
      '<option value="' + esc(key) + '"' + (value === key ? ' selected' : '') + '>' + esc(label) + '</option>').join('') + '</select>';
  }

  function chapterCheckboxes(chosen) {
    return '<fieldset class="online-chapter-checks"><legend>' + esc(ui('scope')) + '</legend>' + index.chapters.map(item =>
      '<label><input type="checkbox" name="chapters" value="' + esc(item.id) + '"' +
      (chosen.includes(item.id) ? ' checked' : '') + '> ' + esc(item.title) + '</label>').join('') + '</fieldset>';
  }

  function editNote(board, current = { id: crypto.randomUUID(), title: '', body: '', when: '', chapters: [],
    order: board.notes.length + 1, color: 'sand', x: 0, y: 0 }) {
    commands = new Map();
    template(navigation('note') + form('save', field('title', input('title', current.title, 'maxlength="100"')) +
      field('noteBody', textarea('body', current.body, 'maxlength="2000"')) +
      field('noteWhen', input('when', current.when, 'maxlength="80"')) + chapterCheckboxes(current.chapters),
    async data => {
      const active = new Set(index.chapters.map(item => item.id));
      const chapters = [...data.getAll('chapters'), ...current.chapters.filter(id => !active.has(id))];
      const next = { ...current, chapters, title: data.get('title'), body: data.get('body'), when: data.get('when') };
      const notes = board.notes.some(item => item.id === current.id)
        ? board.notes.map(item => item.id === current.id ? next : item) : [...board.notes, next];
      await writeBoard(board, notes, board.links);
    }), 'note');
  }

  async function writeBoard(board, notes, links) {
    await api(projectPath() + '/board', 'PUT', { base_revision: board.revision, notes, links }, generation());
    await showBoard();
  }

  async function showMaterials() {
    const material = await api(projectPath() + '/materials');
    commands = new Map();
    const epoch = generation(), path = projectPath() + '/materials';
    const editable = canWrite();
    const items = material.map(item => '<li><span>' + esc(item.name) + '</span>' +
      controls(...(item.file ? [button('download', async () => {
        if (await download({ project: project.id, material: item.id })) say('saved');
      })] : item.url ? [button('openLink', () => window.desk.openOnlineWebLink(item.url))] : []),
      ...(editable ? [button('scope', () => {
        commands = new Map();
        template(navigation('materials') + '<h4>' + esc(item.name) + '</h4>' + form('save', chapterCheckboxes(item.chapters),
          async data => {
            const active = new Set(index.chapters.map(item => item.id));
            // A restricted asset cannot be silently re-shared by dropping a retired chapter.
            if (item.chapters.some(chapter => !active.has(chapter))) throw new OnlineError(409, 'board_deleted_reference');
            await api(path + '/' + item.id + '/scope', 'PUT', { chapters: data.getAll('chapters') }, epoch);
            await showMaterials();
          }), 'material');
      }), ...(item.file ? [button('replace', () => uploadMaterial(item))] : []),
      button('delete', () => confirmInProject('delete', async () => {
        await api(path + '/' + item.id + '?base_revision=' + item.revision, 'DELETE', undefined, epoch);
        await showMaterials();
      }))] : [])) + '</li>');
    template(navigation('materials') + (editable ? controls(button('upload', () => uploadMaterial())) : '') +
      '<ul class="online-list">' + items.join('') + '</ul>', 'materials');
  }

  async function uploadMaterial(item) {
    const result = await bridge('upload', { project: project.id, material: item?.id ?? crypto.randomUUID(), generation: generation(),
      ...(item ? { revision: item.revision } : {}) });
    if (result === null) return;
    response(result);
    await showMaterials();
  }

  panel.addEventListener('click', event => {
    const format = event.target.closest('[data-online-format]');
    if (format && !busy) {
      panel.querySelector('.online-editor')?.focus();
      document.execCommand(format.dataset.onlineFormat, false);
      stageWriting();
      return;
    }
    const button = event.target.closest('button[data-online-action]');
    if (button) task(commands.get(button.dataset.onlineAction));
  });
  panel.addEventListener('pointerdown', event => {
    if (event.target.closest('[data-online-format]')) event.preventDefault();
  });
  panel.addEventListener('submit', event => {
    event.preventDefault();
    const data = new FormData(event.target);
    for (const field of event.target.querySelectorAll('input[type="password"]')) field.value = '';
    task(() => commands.get(event.target.dataset.onlineAction)(data));
  });
  panel.addEventListener('input', event => {
    if (!event.target.closest('[data-online-writing]')) return;
    stageWriting();
  });
  panel.addEventListener('change', event => {
    if (event.target.name !== 'chapter_scope') return;
    for (const fields of panel.querySelectorAll('[data-online-invite]')) {
      fields.hidden = fields.dataset.onlineInvite !== event.target.value;
    }
  });
  panel.addEventListener('paste', event => {
    if (!event.target.closest('.online-editor')) return;
    event.preventDefault();
    const html = event.clipboardData?.getData('text/html');
    if (html) document.execCommand('insertHTML', false, sanitize(html, true));
    else document.execCommand('insertText', false, event.clipboardData?.getData('text/plain') || '');
    if (event.target.closest('[data-online-writing]')) stageWriting();
  });
  panel.addEventListener('drop', event => {
    if (event.target.closest('.online-editor')) event.preventDefault();
  });

  function close() {
    if (!dialog.open) return false;
    if (busy) return true;
    if (dirtyError) { say('localError', true); return true; }
    task(async () => {
      dialog.close();
      panel.replaceChildren();
      commands.clear();
      project = sync = chapter = index = null;
      $(mobile ? '#mobile-navigation' : '#project-menu').focus();
    });
    return true;
  }
  window.closeScripterOnline = close;
  dialog.addEventListener('cancel', event => { event.preventDefault(); close(); });
  $('#close-online').addEventListener('click', close);
  window.addEventListener('beforeunload', event => {
    if (dirtyError || pendingWrites) {
      event.preventDefault();
      event.returnValue = false;
    }
  });
  entry.addEventListener('click', () => {
    if (!flush()) return;
    closeMobilePanels();
    $('#project-options').hidden = true;
    $('#project-menu').setAttribute('aria-expanded', 'false');
    $('#online-title').textContent = ui('online');
    $('#close-online').textContent = ui('local');
    dialog.showModal();
    task(start);
  });
  document.addEventListener('keydown', event => {
    if (!dialog.open || !(event.ctrlKey || event.metaKey) || event.altKey) return;
    const key = event.key.toLowerCase();
    if (key === 'p' || key === 's') event.preventDefault();
    if (key === 's' && project && index) task(() => refreshProject());
  }, true);
  function translateEntry() { entry.querySelector('[data-online-label]').textContent = ui('online'); }
  translateEntry();
  new MutationObserver(translateEntry).observe(document.documentElement, { attributeFilter: ['lang'] });

  // Refresh while the user is reading or between edits, without replacing an active selection or a form.
  setInterval(async () => {
    if (!dialog.open || busy || saveFailed || subpage !== 'chapter') return;
    if (connected && chapter && document.activeElement?.closest?.('[data-online-writing]')) {
      const current = chapter, epoch = generation(), field = panel.querySelector('[data-online-presence]');
      const path = chapterPath(chapter.item.id) + '/presence';
      try {
        if (activeAccess() && chapter.level === 3 && Date.now() - lastEdit < 60000) {
          await api(path, 'POST', undefined, epoch);
        }
        const writers = (await api(path)).filter(person => person.id !== profile.account?.id);
        if (chapter === current && field?.isConnected) {
          field.hidden = !writers.length;
          field.textContent = ui('activeWriters') + ' · ' + writers.map(person => person.name).join(', ');
        }
      } catch {
        if (field) field.hidden = true;
      }
      return;
    }
    if (!connected && !navigator.onLine) return;
    task(() => refreshProject(), true);
  }, 20000);
})();
