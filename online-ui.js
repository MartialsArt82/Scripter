'use strict';

(() => {
  const ui = scripterOnlineText;
  const { OnlineError, response, diskStore, accountKey, manuscript, ProjectSync, invitationCode, invitationLaunch } = scripterOnlineSync;
  const store = diskStore();
  const entry = $('#online-workspace');
  const localEntry = $('#local-projects');
  const dialog = $('#online-dialog');
  const panel = $('#online-content');
  const status = $('#online-status');
  const workspace = $('#online-editor-view');
  const sidebar = $('#online-chapter-list');
  const actions = $('#online-project-actions');
  const accountButton = $('#online-account');
  const workshopOpen = () => !workspace.hidden;
  const roleKeys = { owner: 'owner', author: 'writer', editor: 'editorRole', reader: 'reader' };
  const roles = Object.keys(roleKeys).slice(1);
  const levels = ['none', 'read', 'comment', 'edit'];
  const ceiling = { author: 3, editor: 2, reader: 1 };
  let profile, server, sync, project, chapter, subpage, pendingSave = Promise.resolve();
  let connected = false, busy = false, dirtyError = false, saveFailed = false;
  let index, projects = [], commands = new Map(), commandId = 0, lastEdit = 0, pendingWrites = 0;
  let uploadRetry, localView, workshopStatus;
  let writingSelection;

  const bridge = (operation, args = {}) => window.desk.online(operation, args);
  const accountCache = () => accountKey(profile.origin, profile.account.id);
  const workspaceKey = () => accountCache() + '/last-workspace';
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
    if (workshopOpen() && !dialog.open) {
      workshopStatus = { message, error };
      renderWorkshopStatus();
    }
  }

  function messageFor(error) {
    const code = error.message.replace(/^Error invoking remote method '[^']+': Error: /, '');
    const messages = {
      local_storage: 'localError', invalid_origin: 'invalidOrigin', invalid_link: 'invalidLink',
      invalid_credentials: 'signInAgain', sign_out_first: 'signOutFirst', chapter_not_cached: 'noCache',
      draft_exists: 'occupied', generation_changed: 'migration', server_changed: 'migration',
      invalid_or_expired_token: subpage === 'registrationConfirm' ? 'invalidCode' : 'invalidLink',
      invalid_or_expired_invitation: 'invalidLink',
      invalid_input: 'invalidInput', file_limit: 'limit',
      online_unavailable: 'unavailable', password_mismatch: 'passwordMismatch', invitation_required: 'registrationClosed',
      incorrect_password: 'incorrectPassword', deletion_plan_changed: 'deletionPlanChanged', successor_unavailable: 'successorUnavailable', successor_exists: 'successorExists'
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
    const lockWorkspace = workshopOpen() && !dialog.open;
    if (lockWorkspace) workspace.inert = true;
    if (!quiet) status.textContent = '';
    try {
      await pendingSave;
      if (saveFailed) throw new Error('local_storage');
      await action();
    } catch (error) {
      if (error.status === 401) {
        profile = await bridge('status').catch(() => ({ ...profile, account: null }));
        leaveWorkshop();
        sync = project = chapter = index = server = null;
        projects = [];
        if (profile.account) showProjects();
        else showAccount();
      } else if (project && (error.status === 403 || error.status === 404) && subpage === 'project-sync') {
        await sync.revokeProjection();
        leaveWorkshop();
        chapter = index = null;
        await showDraftsOnly();
      }
      say(messageFor(error), true);
    } finally {
      panel.inert = false;
      if (lockWorkspace) workspace.inert = false;
      panel.setAttribute('aria-busy', 'false');
      busy = false;
      if (queuedInvitation) queueMicrotask(checkInvitations);
    }
  }

  function showOnlineDialog(title = 'online') {
    $('#online-title').textContent = ui(title);
    $('#close-online').textContent = ui(workshopOpen() ? 'returnToProject' : 'local');
    $('#back-online').textContent = '‹ ' + ui('back');
    if (!dialog.open) dialog.showModal();
  }

  function template(html, page) {
    showOnlineDialog(page === 'localProjects' ? 'localProjects' : 'online');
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

  function newPasswordFields() {
    return field('newPassword', password('password', true)) +
      '<div class="password-strength"><meter min="0" max="3" value="0" hidden></meter><small></small></div>' +
      field('repeatPassword', password('repeat', true));
  }

  function matchingPassword(data) {
    const value = data.get('password');
    if (value !== data.get('repeat')) throw new OnlineError(400, 'password_mismatch');
    return value;
  }

  async function showAccount() {
    commands = new Map();
    const account = profile.account;
    translateEntry();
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
      template('<h3>' + esc(account.name) + '</h3>' +
        controls(button('changePassword', showPasswordChange), button('accept', showAcceptInvitation),
          ...(project && canManage() ? [button('invite', showInvitations)] : []),
          button('checkUpdates', () => {
            if (workshopOpen() && index) {
              drawProject();
              renderWorkshopStatus();
            } else closeWorkshop();
            return checkForUpdates(true, () => accountButton.click());
          })) +
        section('server', originForm) + (!profile.durable ? '<p>' + esc(ui('sessionOnly')) + '</p>' : '') +
        controls(button('signOut', () => signOut(false)), button('signOutAll', () => signOut(true)),
          button('forget', async () => { await bridge('forget'); await clearIdentity(); }),
          button('deleteAccount', showAccountDeletion)), 'account');
      return;
    }
    const signIn = form('signIn', field('email', email()) + field('password', password()), async data => {
      response(await bridge('login', Object.fromEntries(data)));
      await start();
    });
    template(signIn + controls(button('register', () => showRegistration()), button('accept', showAcceptInvitation),
      button('forgotPassword', () => showResetRequest(panel.querySelector('[name="email"]').value))) +
      section('server', originForm), 'account');
  }

  function showRegistration(invitation) {
    commands = new Map();
    template(heading('register') + form('register',
      field('email', invitation?.email ? input('email', invitation.email, 'type="email" readonly required') : email()) +
      field('name', input('name', '', 'required maxlength="180" autocomplete="nickname"')) +
      newPasswordFields(), async data => {
        const password = matchingPassword(data);
        const email = data.get('email');
        const name = data.get('name');
        const payload = { email, name, verification: 'code', ...(invitation ? { invitation: invitation.code } : {}) };
        await api('/auth/register', 'POST', payload);
        showRegistrationConfirmation(payload, password, invitation);
      }), 'registration');
  }

  function showRegistrationConfirmation(payload, password, invitation) {
    const { email, name } = payload;
    commands = new Map();
    template(heading('finishRegistration') + '<p>' + esc(ui('registrationMail')) + '</p><p><strong>' +
      esc(email) + '</strong></p>' +
      form('finishRegistration', field('registrationCode', input('code', '',
        'inputmode="numeric" pattern="[0-9]{8}" maxlength="8" autocomplete="one-time-code" required')), async data => {
        await api('/auth/verify', 'POST', { code: data.get('code'), email, name, password });
        if (invitation) {
          const credentials = { email, password };
          password = '';
          response(await bridge('login', credentials));
          profile = await bridge('status');
          return showInvitationEntry(invitation);
        }
        password = '';
        await showAccount();
        say('saved');
      }) + controls(button('resendCode', async () => {
        await api('/auth/register', 'POST', payload);
        say('mailSent');
      })), 'registrationConfirm');
  }

  function showResetRequest(address) {
    commands = new Map();
    template(heading('forgotPassword') + form('resetRequest', field('email',
      input('email', address, 'type="email" autocomplete="email" maxlength="254" required')), async data => {
      await api('/auth/reset/request', 'POST', { email: data.get('email') });
      await showAccount();
      say('mailSent');
    }), 'resetRequest');
  }

  function showPasswordChange() {
    commands = new Map();
    template(heading('changePassword') +
      form('changePassword', field('oldPassword', password('current')) + newPasswordFields(), async data => {
        response(await bridge('password', { current: data.get('current'), password: matchingPassword(data) }));
        await clearIdentity();
        say('saved');
      }), 'changePassword');
  }

  async function showAccountDeletion() {
    const plan = await api('/auth/account-deletion');
    const account = profile.account;
    const cache = accountCache();
    commands = new Map();
    const projects = plan.projects.map(item => '<li><strong>' + esc(item.title) + '</strong><span>' +
      esc(item.successor ? ui('successor') + ' · ' + item.successor_name : ui('projectWillBeDeleted')) + '</span></li>').join('');
    const blocked = plan.projects.some(item => item.successor && !item.eligible);
    const action = blocked ? '<p>' + esc(ui('successorUnavailable')) + '</p>' : form('deleteAccount',
      field('oldPassword', password('current')) +
      '<label class="online-consent"><input type="checkbox" required> ' + esc(ui('confirmAccountDeletion')) + '</label>',
      async data => {
        try {
          response(await bridge('deleteAccount', { current: data.get('current'), confirmation: plan.confirmation }));
        } catch (error) {
          if (error.message === 'deletion_plan_changed' || error.message === 'successor_unavailable') await showAccountDeletion();
          throw error;
        }
        try {
          await store.remove(cache);
          for (const key of await store.keys('project/')) {
            if (key.split('/')[2] === account.id) await store.remove(key);
          }
        } finally {
          await clearIdentity();
        }
        say('accountDeleted');
      });
    template(heading('deleteAccount') + '<p>' + esc(ui('accountDeletionWarning')) + '</p>' +
      (projects ? '<ul class="online-list">' + projects + '</ul>' : '') + action, 'accountDeletion');
  }

  async function acceptInvitation(code) {
    const current = await api('/server');
    const accepted = await api('/invites/accept', 'POST', { token: code }, current.generation);
    await loadProjects();
    const item = projects.find(candidate => candidate.id === accepted.project);
    if (!item) throw new OnlineError(404, 'not_found');
    await openProject(item);
  }

  async function inspectInvitation(code) {
    const info = await api('/invites/inspect', 'POST', { token: code });
    showInvitationEntry({ ...info, code });
  }

  function showInvitationEntry(invitation) {
    commands = new Map();
    const title = '<h3>' + esc(invitation.title) + '</h3>';
    if (profile.account) {
      template(title + '<p>' + esc(profile.account.name) + '</p>' + controls(
        button('accept', () => acceptInvitation(invitation.code)),
        button('signOut', async () => {
          await signOut(false);
          await inspectInvitation(invitation.code);
        })), 'acceptInvitation');
      return;
    }
    if (invitation.registration_needed) return showRegistration(invitation);
    const address = invitation.email ? input('email', invitation.email, 'type="email" readonly required') : email();
    template(title + form('signIn', field('email', address) + field('password', password()), async data => {
      response(await bridge('login', Object.fromEntries(data)));
      profile = await bridge('status');
      showInvitationEntry(invitation);
    }) + controls(button('register', () => showRegistration(invitation))), 'acceptInvitation');
  }

  function showAcceptInvitation() {
    commands = new Map();
    template(heading('accept') + form('accept', field('link', link('invite')),
      data => inspectInvitation(token(data, 'invite'))), 'acceptInvitation');
  }

  async function handleInvitationLaunch({ origin, code }) {
    profile = await bridge('status');
    if (profile.origin === origin) return inspectInvitation(code);
    if (profile.account) {
      await showAccount();
      throw new OnlineError(409, 'sign_out_first');
    }
    commands = new Map();
    template(heading('server') + '<p>' + esc(origin) + '</p>' +
      controls(button('continueInvitation', async () => {
        await bridge('configure', { origin });
        profile = await bridge('status');
        return inspectInvitation(code);
      })), 'acceptInvitation');
  }

  async function clearIdentity() {
    leaveWorkshop();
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
    translateEntry();
    if (!profile.account) return showAccount();
    await loadProjects();
    showProjects();
  }

  async function restoreWorkspace() {
    profile = await bridge('status');
    translateEntry();
    if (!profile.account || dialog.open || modal.open || queuedInvitation) return;
    const saved = await store.get(workspaceKey());
    if (!saved) return;
    await loadProjects();
    if (server?.id !== saved.server || dialog.open || modal.open || queuedInvitation) return;
    const previous = projects.find(item => item.id === saved.project && item.lifecycle !== 'deleted');
    if (previous) await openProject(previous, saved.chapter);
  }

  async function rememberWorkspace(chapterId) {
    const key = workspaceKey();
    const saved = { server: index.server.id, project: project.id, chapter: chapterId };
    const previous = await store.get(key);
    if (previous?.server !== saved.server || previous?.project !== saved.project || previous?.chapter !== saved.chapter) {
      await store.put(key, saved);
    }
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
    leaveWorkshop();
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
    template(controls(button('sync', () => withSync(async () => {
      await loadProjects();
      showProjects();
      say(connected ? 'synced' : 'offline');
    })),
      button('drafts', allDrafts), button('account', showAccount)) +
      (rows.length ? '<ul class="online-list">' + rows.join('') + '</ul>' : '<p>' + esc(ui('noProjects')) + '</p>') +
      (connected ? section('newProject', create) + controls(button('accept', showAcceptInvitation), button('import', importProject)) : ''), 'projects');
  }

  async function showLocalProjects() {
    const items = await window.desk.localProjects();
    commands = new Map();
    const rows = items.map(item => '<li>' +
      button(item.title || t('Ohne Titel'), () => runProjectAction('open-local', false, { id: item.id }),
        item.current && !workshopOpen() ? 'aria-current="true"' : '', true) + '</li>');
    template((rows.length ? '<ul class="online-list">' + rows.join('') + '</ul>' : '<p>' + esc(ui('noLocalProjects')) + '</p>') +
      controls(button('openLocalFile', () => runProjectAction('open-local'))), 'localProjects');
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
    sync = new ProjectSync(store, server, profile.account.id, project.id, api, true);
    if (project.lifecycle === 'deleted') {
      leaveWorkshop();
      return showSettings();
    }
    await refreshProject(selected);
  }

  async function refreshProject(selected, { keepPanel = false, openFirst = true } = {}) {
    if (!sync || !project) return;
    const page = subpage;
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
    const wanted = index.chapters.find(item => item.id === current)?.id ?? (openFirst ? index.chapters[0]?.id : undefined);
    if (wanted) {
      try { await openChapter(wanted, !keepPanel); }
      catch (error) {
        if (error.message !== 'chapter_not_cached') throw error;
        chapter = null;
        if (!keepPanel) drawProject();
        say('noCache', true);
      }
    } else {
      chapter = null;
      if (!keepPanel) {
        if (connected) await rememberWorkspace(null);
        drawProject();
      }
      await syncStatus();
    }
    if (keepPanel) subpage = page;
  }

  function navigation(current) {
    return controls(button('back', async () => { await loadProjects(); showProjects(); }),
      button('sync', refreshFromPanel),
      button('drafts', showDrafts),
      ...(index && connected ? [button('board', showBoard), button('materials', showMaterials),
        button('export', async () => {
          if (await download({ project: project.id })) say('saved');
        })] : []),
      ...(canManage() ? [button('settings', showSettings)] : [])) +
      '<h3 data-online-project-title>' + esc(project.title) + '</h3>' +
      (project.lifecycle !== 'active' ? '<p>' + esc(ui(project.lifecycle)) + '</p>' : '') +
      (current ? '<p>' + esc(ui(current)) + '</p>' : '');
  }

  async function download(args) {
    const result = await bridge('download', args);
    if (result === null) return false;
    response(result);
    return true;
  }

  async function openChapter(id, display = true) {
    let found;
    try { found = await sync.load(index, id, connected); }
    catch (error) {
      if (!connected || !isNetwork(error)) throw error;
      connected = false;
      found = await sync.load(index, id, false);
    }
    chapter = found;
    lastEdit = 0;
    if (connected) {
      const path = chapterPath(id);
      try {
        const [comments, presence] = await Promise.all([
          api(path + '/comments'), api(path + '/presence').catch(() => [])
        ]);
        chapter.comments = comments.comments;
        chapter.presence = presence;
      } catch (error) {
        if (!isNetwork(error)) throw error;
        connected = false;
      }
    }
    if (display) {
      await rememberWorkspace(id);
      drawProject();
    }
    await syncStatus();
  }

  async function syncStatus() {
    if (chapter?.draft?.issue) say('stale', true);
    else if (!connected) say('offline');
    else if ((await sync.journal.list()).length) say('savedLocal');
    else say('synced');
  }

  function renderWorkshopStatus() {
    const node = $('#save-status');
    node.textContent = ui(workshopStatus?.message || 'syncing');
    node.dataset.error = String(workshopStatus?.error ?? false);
  }

  function leaveWorkshop() {
    if (!workshopOpen()) return;
    workspace.hidden = true;
    workspace.replaceChildren();
    writingSelection = null;
    workshopStatus = null;
    sidebar.hidden = actions.hidden = $('#online-project-status').hidden = true;
    sidebar.replaceChildren();
    actions.replaceChildren();
    $('#chapter-list').hidden = $('#local-project-status').hidden = false;
    $('#add-chapter').disabled = $('#new-chapter').disabled = false;
    delete document.body.dataset.onlineWorkshop;
    document.body.classList.remove('focus');
    const saved = $('#save-status');
    delete saved.dataset.error;
    saved.textContent = dirty ? t('Speichert …') : t('Lokal gespeichert');
    $('#mobile-tools').setAttribute('aria-controls', 'chapter-tools');
    renderProject();
    showView(localView);
    translateEntry();
  }

  function chapterOrder(position) {
    return String(position + 1).padStart(2, '0');
  }

  function renderOnlineSidebar() {
    const placeholders = (index.locked_positions || []).map(position => ({ position, level: 0 }));
    const rows = [...index.chapters, ...placeholders].sort((a, b) => a.position - b.position);
    sidebar.innerHTML = rows.map(item => {
      const current = item.id === chapter?.item.id && item.level > 0;
      const label = item.level ? item.title || t('Ohne Titel') : ui('lockedChapter');
      const classes = (current ? ' current' : '') + (item.level < 3 || !activeAccess() ? ' chapter-readonly' : '');
      const attributes = item.level
        ? 'data-online-action="' + bind(() => { closeMobilePanels(); return openChapter(item.id); }) + '"'
        : 'disabled class="chapter-locked"';
      const readonly = item.level > 0 && item.level < 3;
      return '<div class="chapter-row' + classes + '"><button type="button" ' + attributes +
        (current ? ' aria-current="true"' : '') + (readonly ? ' aria-label="' + esc(label + ' · ' + ui(levels[item.level])) + '"' : '') +
        '><span class="order">' + chapterOrder(item.position) + '</span><span>' + esc(label) + '</span></button></div>';
    }).join('');
    actions.innerHTML = sidebarButton('sync', 'check', refreshFromWorkshop) +
      (canManage() ? sidebarButton('settings', 'settings', showSettings) : '') +
      (canManage() ? sidebarButton('rights', 'fingerprint', showMembers) : '') +
      (connected && chapter?.level === 3 ? sidebarButton('history', 'undo-2', showHistory) : '') +
      sidebarButton('drafts', 'file-text', showDrafts) +
      sidebarButton('local', 'hard-drive', switchToLocal);
    $('#new-chapter').disabled = $('#add-chapter').disabled = !canWrite();
    decorate(actions);
  }

  function sidebarButton(key, icon, action) {
    return '<button class="nav-item" type="button" data-online-action="' + bind(action) +
      '"><span data-icon="' + icon + '"></span><span>' + esc(ui(key)) + '</span></button>';
  }

  function showWorkshop() {
    if (!workshopOpen()) {
      localView = view;
      showView('editor');
    }
    if (dialog.open) dialog.close();
    panel.replaceChildren();
    workspace.hidden = sidebar.hidden = actions.hidden = $('#online-project-status').hidden = false;
    $('#editor-view').hidden = $('#chapter-list').hidden = $('#local-project-status').hidden = true;
    document.body.dataset.onlineWorkshop = '';
    $('#project-name').textContent = $('#crumb-project').textContent = project.title;
    $('#project-category').textContent = ui('onlineProject');
    const symbol = $('#project-menu .project-symbol');
    symbol.dataset.icon = 'globe';
    symbol.replaceChildren();
    decorate($('#project-menu'));
    $('#online-project-status > span:last-child').textContent = ui('onlineProject');
    $('#mobile-tools').setAttribute('aria-controls', 'online-chapter-tools');
    applyAppearance(index.accent ?? state.accent, state.settings.theme, readingAccess);
    translateEntry();
  }

  function editableChapter() {
    return chapter?.level === 3 && activeAccess();
  }

  function writingToolbar(writable) {
    const localToolbar = $('#editor-view .toolbar');
    const toolbar = localToolbar.cloneNode(false);
    for (const control of localToolbar.children) {
      if (control.matches('#dictate')) continue;
      const button = control.cloneNode(true);
      for (const node of [button, ...button.querySelectorAll('[id]')]) {
        if (node.id) node.id = 'online-' + node.id;
      }
      const edit = button.matches('[data-command], #online-highlight-text') || button.querySelector('select');
      if (edit && !writable) (button.querySelector('select') || button).disabled = true;
      if (button.id === 'online-add-comment') button.disabled = !connected || !activeAccess() || chapter.level < 2;
      if (button.id === 'online-print-chapter') button.disabled = !connected;
      if (button.id === 'online-focus-mode') button.setAttribute('aria-pressed', String(document.body.classList.contains('focus')));
      toolbar.append(button);
    }
    return toolbar;
  }

  function drawProject() {
    commands = new Map();
    subpage = 'chapter';
    writingSelection = null;
    showWorkshop();
    renderOnlineSidebar();
    if (mobile) $('#mobile-tools').hidden = !chapter;
    if (!chapter) {
      workspace.innerHTML = '<main class="editor-zone"><p>' + esc(ui('noChapters')) + '</p></main>';
      $('#status-count').textContent = $('#total-words').textContent = '';
      return;
    }
    const writable = editableChapter();
    const value = chapter.writing ?? chapter.draft?.content ?? manuscript(chapter.item);
    const position = index.chapters.find(item => item.id === chapter.item.id).position;
    const writers = (chapter.presence || []).filter(person => person.id !== profile.account.id);
    workspace.innerHTML = '<main class="editor-zone"><div class="chapter-heading">' +
      '<div class="chapter-number">' + esc(ui('chapter') + ' ' + chapterOrder(position)) + '</div>' +
      '<input class="chapter-title" name="title" data-online-writing aria-label="' + esc(t('Kapiteltitel')) +
      '" maxlength="180" value="' + esc(value.title) + '"' + (writable ? '' : ' readonly') + '>' +
      '<div class="chapter-metrics"></div>' +
      '<p class="online-presence" data-online-presence' +
      (writers.length ? '>' + esc(ui('activeWriters') + ' · ' + writers.map(person => person.name).join(', ')) : ' hidden>') + '</p>' +
      '</div><section class="sheet" aria-label="' + esc(ui('manuscript')) + '">' +
      '<div class="online-sheet-text manuscript-text" data-online-writing role="textbox" aria-multiline="true" aria-label="' +
      esc(ui('manuscript')) + '" lang="' + esc(state.settings.lang) + '" ' +
      (writable ? 'contenteditable="true" spellcheck="true" data-placeholder="' + esc(t('Beginne hier mit deinem Kapitel …')) + '"' :
        'aria-readonly="true" tabindex="0"') + '>' + sanitize(value.html, true) + '</div></section></main>' +
      '<aside id="online-chapter-tools" class="inspector" aria-label="' + esc(ui('intent')) + '">' +
      '<section class="panel goal-panel"><div class="panel-title"><span class="panel-icon" data-icon="target"></span><h2>' +
      esc(ui('intent')) + '</h2></div><div class="goal-metric"></div><progress max="100" aria-label="' + esc(ui('goal')) + '"></progress>' +
      field('goal', input('goal', value.goal, 'data-online-writing type="number" min="0" max="10000000"' + (writable ? '' : ' readonly'))) +
      field('intent', textarea('intent', value.intent, 'data-online-writing maxlength="4000"' + (writable ? '' : ' readonly'))) +
      '</section>' + (connected ? '<section class="panel">' + commentsMarkup() + '</section>' : '') + '</aside>';
    workspace.querySelector('.sheet').prepend(writingToolbar(writable));
    decorate(workspace);
    refreshWorkshopMetrics();
  }

  function refreshWorkshopMetrics() {
    const value = workspace.querySelector('.online-sheet-text').innerText;
    const count = words(value).length;
    const target = Number(workspace.querySelector('[name="goal"]').value) || 0;
    const summary = number(count) + ' ' + t(count === 1 ? 'Wort' : 'Wörter');
    const metrics = summary + ' · ' + number(value.length) + ' ' + t('Zeichen');
    workspace.querySelector('.chapter-metrics').textContent = $('#status-count').textContent = metrics;
    $('#total-words').textContent = summary;
    workspace.querySelector('.goal-metric').textContent = target ? summary + ' / ' + number(target) : summary;
    const progress = workspace.querySelector('progress');
    progress.hidden = !target;
    progress.value = target ? Math.min(100, 100 * count / target) : 0;
  }

  async function withSync(action) {
    const indicator = dialog.open ? status : $('#save-status');
    indicator.dataset.syncing = '';
    say('syncing');
    try { await action(); }
    finally { delete indicator.dataset.syncing; }
  }

  function refreshFromWorkshop() {
    return withSync(() => refreshProject(undefined, { openFirst: false }));
  }

  function refreshFromPanel() {
    return withSync(async () => {
      await refreshProject(undefined, { keepPanel: true, openFirst: false });
      if (!connected) return;
      const redraw = { settings: showSettings, members: showMembers, invitations: showInvitations,
        board: showBoard, materials: showMaterials, drafts: showDrafts };
      if (redraw[subpage]) await redraw[subpage]();
      else panel.querySelector('[data-online-project-title]').textContent = project.title;
    });
  }

  function stageWriting() {
    if (!workshopOpen() || !editableChapter()) return;
    const editable = workspace.querySelector('.online-sheet-text');
    const content = {
      title: workspace.querySelector('[name="title"]').value,
      html: sanitize(editable.innerHTML === '<br>' ? '' : editable.innerHTML, true),
      intent: workspace.querySelector('[name="intent"]').value,
      goal: Math.min(10000000, Math.max(0, Math.floor(Number(workspace.querySelector('[name="goal"]').value) || 0)))
    };
    chapter.writing = content;
    const label = sidebar.querySelector('[aria-current] span:last-child');
    if (label) label.textContent = content.title || t('Ohne Titel');
    refreshWorkshopMetrics();
    const journal = sync.journal, epoch = index.server.generation, base = chapter.item;
    lastEdit = Date.now();
    pendingWrites++;
    const save = journal.save(epoch, base.id, base, content);
    pendingSave = save.then(() => {
      saveFailed = false;
      dirtyError = false;
      if (workshopOpen()) say(connected ? 'savedLocal' : 'offline');
    }, () => {
      saveFailed = true;
      dirtyError = true;
      if (workshopOpen()) say('localError', true);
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
      esc(ui(roleKeys[member.role]) + (member.successor ? ' · ' + ui('successor') : '')) + '</span>' + (member.role !== 'owner' ? controls(
        button('rights', () => memberRights(member, rights)),
        button(member.successor ? 'removeSuccessor' : 'setSuccessor', () => confirmSuccessor(member)),
        button('removeMember', () => confirmInProject('removeMember', async () => {
          await api(path + '/members/' + member.id, 'DELETE', undefined, epoch);
          await showMembers();
        }))
      ) : '') + '</li>').join('') + '</ul>', 'members');
  }

  function confirmSuccessor(member) {
    commands = new Map();
    const verb = member.successor ? 'removeSuccessor' : 'setSuccessor';
    template(navigation('members') + heading(verb) + '<p><strong>' + esc(member.name) + '</strong></p><p>' +
      esc(ui(member.successor ? 'removeSuccessorWarning' : 'successorWarning')) + '</p>' +
      form(verb, '<label class="online-consent"><input type="checkbox" required> ' + esc(ui('confirmSuccessor')) + '</label>',
        async () => {
          await api(projectPath() + '/successor', 'PUT', { account: member.successor ? null : member.id, confirmed: true }, generation());
          await showMembers();
          say('saved');
        }), 'successor');
  }

  function memberRights(member, rights) {
    commands = new Map();
    const path = projectPath() + '/members/' + member.id, epoch = generation();
    const options = levels.slice(0, ceiling[member.role] + 1).map(level => [level, level]);
    const changes = canWrite() ? form('save', field('members', select('role', [...roles.map(role => [role, roleKeys[role]]), ['successor', 'successor']],
      member.successor ? 'successor' : member.role)),
      async data => {
        if (data.get('role') === 'successor') return member.successor ? showMembers() : confirmSuccessor(member);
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
      field('email', email()) +
      field('members', select('role', [...roles.map(role => [role, roleKeys[role]]), ['successor', 'successor']], 'reader')) +
      '<div data-successor-warning hidden><p>' + esc(ui('successorInviteWarning')) + '</p><label><input type="checkbox" name="confirm_successor"> ' +
      esc(ui('confirmSuccessor')) + '</label></div>' +
      field('scope', select('chapter_scope', [['none', 'none'], ['all', 'all'], ['selected', 'selected']], 'none')) +
      '<div data-online-invite="all" hidden>' + field('defaultRight', select('initial_access',
        [['', 'roleMaximum'], ...levels.map(level => [level, level])], '')) + '</div>' +
      '<div data-online-invite="selected" hidden>' + (index.chapters.length ? index.chapters.map(item =>
        '<label class="online-field"><span>' + esc(item.title) + '</span>' +
        select('chapter_' + item.id, levels.map(level => [level, level]), 'none') + '</label>').join('') :
        '<p>' + esc(ui('noChapters')) + '</p>') + '</div>',
    async data => {
      const successor = data.get('role') === 'successor', scope = data.get('chapter_scope');
      if (successor && !data.has('confirm_successor')) throw new OnlineError(400, 'invalid_input');
      const body = { role: successor ? 'author' : data.get('role'), chapter_scope: scope, email: data.get('email'),
        send_email: true, successor };
      if (scope === 'all' && data.get('initial_access')) body.initial_access = data.get('initial_access');
      if (scope === 'selected') {
        body.chapters = Object.fromEntries(index.chapters.map(item => [item.id, data.get('chapter_' + item.id)])
          .filter(([, level]) => level && level !== 'none'));
        if (!Object.keys(body.chapters).length) throw new OnlineError(400, 'invalid_input');
      }
      const result = await api(path, 'POST', body, epoch);
      showInvitationLink(result.link, result.mail_queued ? 'invitationMailQueued' : 'invitationMailUnavailable');
    }) : '';
    const rows = invited.map(item => '<li><span>' + esc(item.email || ui(roleKeys[item.role])) + (item.successor ? ' · ' + esc(ui('successor')) : '') + '</span><time>' +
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

  function showInvitationLink(value, message) {
    commands = new Map();
    template(navigation('inviteLinks') + (message ? '<p>' + esc(ui(message)) + '</p>' : '') + field('link', input('created_link', value, 'readonly')) +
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

  function runCommand(event) {
    const button = event.target.closest('button[data-online-action]');
    if (!button) return;
    const action = commands.get(button.dataset.onlineAction);
    if (action) task(action);
  }

  panel.addEventListener('click', runCommand);
  sidebar.addEventListener('click', runCommand);
  actions.addEventListener('click', event => {
    if (event.target.closest('button')) closeMobilePanels();
    runCommand(event);
  });
  workspace.addEventListener('click', runCommand);
  panel.addEventListener('submit', event => {
    event.preventDefault();
    const data = new FormData(event.target);
    task(() => commands.get(event.target.dataset.onlineAction)(data));
  });
  panel.addEventListener('input', event => {
    const input = event.target;
    if (input.name !== 'password' || input.autocomplete !== 'new-password') return;
    const strength = input.form.querySelector('.password-strength');
    const value = input.value;
    const units = [...value];
    const variety = [/\p{Lu}/u, /\p{Ll}/u, /\p{N}/u, /[^\p{L}\p{N}\s]/u].filter(rule => rule.test(value)).length;
    const score = units.length < 12 || new Set(units).size < 6 || /^(?:password|passwort|qwerty|123456)/i.test(value) ? 1 :
      units.length >= 16 && (variety >= 3 || value.trim().split(/\s+/).length >= 4) ? 3 : 2;
    const meter = strength.querySelector('meter');
    const label = ui(['', 'weakPassword', 'fairPassword', 'strongPassword'][score]);
    meter.value = score;
    meter.hidden = !value;
    meter.setAttribute('aria-label', label);
    strength.dataset.strength = String(score);
    strength.querySelector('small').textContent = value ? label : '';
  });
  panel.addEventListener('change', event => {
    if (event.target.name === 'role') {
      const warning = event.target.form?.querySelector('[data-successor-warning]');
      if (warning) {
        warning.hidden = event.target.value !== 'successor';
        warning.querySelector('input').required = !warning.hidden;
      }
    }
    if (event.target.name !== 'chapter_scope') return;
    for (const fields of panel.querySelectorAll('[data-online-invite]')) {
      fields.hidden = fields.dataset.onlineInvite !== event.target.value;
    }
  });
  function pasteWriting(event) {
    const field = event.target.closest('.online-sheet-text, [data-online-merge]');
    if (!field) return;
    event.preventDefault();
    if (!field.isContentEditable) return;
    const html = event.clipboardData?.getData('text/html');
    if (html) document.execCommand('insertHTML', false, sanitize(html));
    else document.execCommand('insertText', false, event.clipboardData?.getData('text/plain') || '');
    if (workspace.contains(field)) stageWriting();
  }
  workspace.addEventListener('paste', pasteWriting);
  panel.addEventListener('paste', pasteWriting);
  for (const root of [workspace, panel]) {
    root.addEventListener('drop', event => {
      if (event.target.closest('.online-sheet-text, [data-online-merge]')) event.preventDefault();
    });
  }
  workspace.addEventListener('input', event => {
    if (event.target.closest('[data-online-writing]')) stageWriting();
  });

  function selectWriting() {
    const selection = getSelection();
    const editable = workspace.querySelector('.online-sheet-text');
    if (selection?.rangeCount && editable?.contains(selection.getRangeAt(0).commonAncestorContainer)) {
      writingSelection = selection.getRangeAt(0).cloneRange();
      for (const button of workspace.querySelectorAll('[data-command]')) {
        button.classList.toggle('on', document.queryCommandState(button.dataset.command));
      }
    }
  }

  function formatWriting(command, value = null) {
    if (!editableChapter()) return;
    const editable = workspace.querySelector('.online-sheet-text');
    editable.focus();
    if (writingSelection && editable.contains(writingSelection.commonAncestorContainer)) {
      const selection = getSelection();
      selection.removeAllRanges();
      selection.addRange(writingSelection);
    }
    document.execCommand(command, false, value);
    selectWriting();
    stageWriting();
  }

  document.addEventListener('selectionchange', () => {
    if (workshopOpen() && !dialog.open) selectWriting();
  });
  workspace.addEventListener('mousedown', event => {
    if (event.target.closest('[data-command], #online-highlight-text, #online-add-comment')) event.preventDefault();
  });
  workspace.addEventListener('click', event => {
    if (event.target.closest('a')) event.preventDefault();
    const control = event.target.closest('.toolbar button');
    if (!control || control.disabled) return;
    if (control.dataset.command) formatWriting(control.dataset.command);
    else if (control.id === 'online-focus-mode') {
      document.body.classList.toggle('focus');
      control.setAttribute('aria-pressed', String(document.body.classList.contains('focus')));
    } else if (control.id === 'online-print-chapter') task(printOnlineChapter);
    else if (control.id === 'online-add-comment') task(() => commentForm(chapter.item.id, {
      quote: writingSelection?.toString().slice(0, 400) || ''
    }));
    else if (control.id === 'online-highlight-text') {
      if (!writingSelection?.toString()) return toast(t('Markiere zuerst eine Textstelle im Manuskript.'));
      const colors = Object.entries(highlightColors).map(([label, color]) => option(color, t(label))).join('');
      openModal(t('Text farblich markieren'), field(t('Markierungsfarbe'),
        '<select name="color" autofocus>' + colors + option('transparent', t('Markierung entfernen')) + '</select>'), data => {
        modal.close();
        formatWriting('hiliteColor', data.get('color'));
        return false;
      }, t('Anwenden'));
    }
  });
  workspace.addEventListener('change', event => {
    if (event.target.id === 'online-block') formatWriting('formatBlock', event.target.value);
  });

  async function printOnlineChapter() {
    if (!chapter || !connected) return;
    // Confirm current read access before opening a native print dialog.
    await api(chapterPath(chapter.item.id));
    const content = chapter.writing ?? chapter.draft?.content ?? manuscript(chapter.item);
    await window.desk.publish('print-chapter', {
      title: project.title, author: index.author || '', settings: state.settings,
      editorTypography: readingAccess,
      chapters: [{ title: content.title || t('Ohne Titel'), html: chapterPrintHtml(content.html, chapter.comments ?? [], false) }]
    });
  }

  function closeWorkshop() {
    leaveWorkshop();
    if (dialog.open) dialog.close();
    panel.replaceChildren();
    commands.clear();
    project = sync = chapter = index = null;
    $(mobile ? '#mobile-navigation' : '#project-menu').focus();
  }

  async function switchToLocal() {
    await store.remove(workspaceKey());
    closeWorkshop();
  }

  function close() {
    if (!dialog.open) return false;
    if (busy) return true;
    if (dirtyError) { say('localError', true); return true; }
    task(async () => {
      if (workshopOpen() && index) {
        drawProject();
        renderWorkshopStatus();
        workspace.querySelector('.online-sheet-text')?.focus();
      } else closeWorkshop();
    });
    return true;
  }
  window.closeScripterOnline = close;
  dialog.addEventListener('cancel', event => { event.preventDefault(); close(); });
  $('#close-online').addEventListener('click', close);
  $('#back-online').addEventListener('click', () => {
    if (subpage === 'registrationConfirm') return task(showAccount);
    if (['registration', 'resetRequest', 'changePassword', 'acceptInvitation', 'accountDeletion'].includes(subpage)) return task(showAccount);
    if (['rights', 'successor'].includes(subpage)) return task(showMembers);
    if (subpage === 'revision') return task(showHistory);
    if (subpage === 'account' && profile?.account && !workshopOpen()) return task(start);
    return close();
  });
  window.addEventListener('beforeunload', event => {
    if (dirtyError || pendingWrites) {
      event.preventDefault();
      event.returnValue = false;
    }
  });

  function openOnline(action, title) {
    if (!state || busy || !flush()) return;
    closeMobilePanels();
    $('#project-options').hidden = true;
    $('#project-menu').setAttribute('aria-expanded', 'false');
    showOnlineDialog(title);
    task(action);
  }
  let queuedInvitation;
  function queueInvitation(link) {
    const origin = new URL(link.origin).origin;
    queuedInvitation = invitationLaunch('scripter://invite?server=' + encodeURIComponent(origin) + '&invite=' + encodeURIComponent(link.code));
  }
  window.scripterNativeInvitation = url => {
    try { queuedInvitation = invitationLaunch(url); }
    catch { return false; }
    checkInvitations();
    return true;
  };
  async function receiveInvitation() {
    const link = await window.desk.takeInvitation?.();
    if (link) queueInvitation(link);
    if (!queuedInvitation || !state || busy || modal.open) return;
    const invitation = queuedInvitation;
    queuedInvitation = null;
    openOnline(() => handleInvitationLaunch(invitation));
  }
  function checkInvitations() { receiveInvitation().catch(() => toast(ui('invalidLink'), true)); }
  if (mobile && location.hash.startsWith('#invitation=')) {
    const url = new URLSearchParams(location.hash.slice(1)).get('invitation');
    history.replaceState(null, '', location.pathname + location.search);
    if (url) window.scripterNativeInvitation(url);
  }
  window.desk.onInvitation?.(checkInvitations);
  window.addEventListener('scripter-ready', async () => {
    try { await receiveInvitation(); }
    catch { toast(ui('invalidLink'), true); }
    if (!busy) task(restoreWorkspace, true);
  });
  modal.addEventListener('close', checkInvitations);
  entry.addEventListener('click', () => openOnline(start));
  localEntry.addEventListener('click', () => openOnline(showLocalProjects, 'localProjects'));
  accountButton.addEventListener('click', () => openOnline(async () => {
    profile = await bridge('status');
    await showAccount();
  }));

  async function exportOnlineProject() {
    if (!connected) { say('offline'); return; }
    if (await download({ project: project.id })) toast(ui('saved'));
  }

  async function previewOnlineProject() {
    if (!connected) { say('offline'); return; }
    const current = await sync.sync();
    const chapters = [];
    for (const item of current.chapters) {
      const content = await api(chapterPath(item.id));
      chapters.push({ title: content.title || t('Ohne Titel'), html: sanitize(content.html) });
    }
    if (!chapters.length) { say('noChapters'); return; }
    const book = { title: current.title, author: current.author || '', settings: state.settings, chapters };
    if (mobile) openModal(t('Satzvorschau'), '<div class="mobile-book">' + window.desk.publicationMarkup(book) + '</div>');
    else await window.desk.publish('preview', book);
    await refreshProject();
  }

  window.scripterOnlineWorkshop = {
    async localProjectOpened() {
      if (workshopOpen()) {
        try { await store.remove(workspaceKey()); }
        catch { toast(ui('localError'), true); }
      }
      closeWorkshop();
    },
    accent() { return workshopOpen() ? index?.accent : undefined; },
    navigate(name) {
      if (!workshopOpen()) return false;
      closeMobilePanels();
      if (name === 'storyboard' || name === 'material') task(async () => {
        if (!connected) { say('offline'); return; }
        await (name === 'storyboard' ? showBoard() : showMaterials());
      });
      if (name === 'layout') task(previewOnlineProject);
      return true;
    },
    addChapter() {
      if (!workshopOpen()) return false;
      if (canWrite()) {
        closeMobilePanels();
        task(chapterForm);
      }
      return true;
    },
    export() {
      if (!workshopOpen()) return false;
      task(exportOnlineProject);
      return true;
    },
    print() {
      if (!workshopOpen()) return false;
      if (!connected) say('offline');
      else if (chapter) task(printOnlineChapter);
      return true;
    },
    async projectAction(action) {
      if (!workshopOpen()) return false;
      if (action === 'meta') {
        if (canManage()) task(showSettings);
        else toast(ui(connected ? 'permission' : 'offline'), true);
        return true;
      }
      if (['backup', 'copy-cloud'].includes(action)) {
        task(exportOnlineProject);
        return true;
      }
      if (busy || dirtyError || pendingWrites) return true;
      try {
        await switchToLocal();
        return false;
      } catch {
        toast(ui('localError'), true);
        return true;
      }
    }
  };

  document.addEventListener('keydown', event => {
    const key = event.key.toLowerCase();
    const shortcut = (event.ctrlKey || event.metaKey) && !event.altKey && !event.shiftKey;
    if (dialog.open) {
      if (shortcut && (key === 'p' || key === 's')) event.preventDefault();
      return;
    }
    if (!workshopOpen() || modal.open) return;
    if (key === 'escape' && document.body.classList.contains('focus')) {
      document.body.classList.remove('focus');
      workspace.querySelector('#online-focus-mode')?.setAttribute('aria-pressed', 'false');
    }
    if (!shortcut) return;
    if (key === 'p' || key === 's') event.preventDefault();
    if (key === 's' && !event.repeat) task(refreshFromWorkshop);
    if (key === 'p' && !event.repeat) window.scripterOnlineWorkshop.print();
  }, true);
  function translateEntry() {
    entry.querySelector('[data-online-label]').textContent = ui('online');
    localEntry.querySelector('[data-local-label]').textContent = ui('localProjects');
    accountButton.lastElementChild.textContent = ui(profile?.account ? 'account' : 'signIn');
  }
  translateEntry();
  new MutationObserver(() => {
    translateEntry();
    if (workshopOpen() && index && !dialog.open) task(async () => { drawProject(); renderWorkshopStatus(); });
  }).observe(document.documentElement, { attributeFilter: ['lang'] });

  // Refresh while the user is reading or between edits, without replacing an active selection or a form.
  setInterval(async () => {
    if (!workshopOpen() || dialog.open || modal.open || busy || saveFailed || subpage !== 'chapter') return;
    if (connected && chapter && workspace.contains(document.activeElement) && document.activeElement?.closest?.('[data-online-writing]')) {
      const current = chapter, epoch = generation(), field = workspace.querySelector('[data-online-presence]');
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
