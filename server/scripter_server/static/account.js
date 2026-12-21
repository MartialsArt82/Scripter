'use strict';
const byId = id => document.getElementById(id);
const fragment = new URLSearchParams(location.hash.slice(1));
history.replaceState(null, '', '/account');
const status = message => { byId('status').textContent = message; };

async function post(path, body, token) {
  const headers = { 'Content-Type': 'application/json' };
  if (token) headers.Authorization = 'Bearer ' + token;
  if (path === 'invites/accept') {
    const identity = await fetch('/v1/server');
    if (!identity.ok) throw new Error('Der Server ist vorübergehend nicht erreichbar.');
    headers['X-Scripter-Generation'] = (await identity.json()).generation;
  }
  const response = await fetch('/v1/' + path, { method: 'POST', headers, body: JSON.stringify(body) });
  if (!response.ok) {
    const { detail } = await response.json();
    const messages = {
      invalid_credentials: 'Anmeldung fehlgeschlagen. Prüfe das Passwort und bestätige zuerst deine E-Mail-Adresse.',
      invitation_required: 'Für die Registrierung brauchst du einen Einladungslink oder Code.',
      invalid_or_expired_invitation: 'Diese Einladung ist ungültig, abgelaufen oder für eine andere E-Mail-Adresse bestimmt.',
      already_member: 'Du bist bereits Mitglied dieses Projekts.',
      rate_limit: 'Zu viele Versuche. Versuche es später erneut.',
      invalid_or_expired_token: 'Der Link ist ungültig oder abgelaufen.',
      invalid_input: 'Prüfe deine Eingaben. Neue Passwörter benötigen mindestens 12 Zeichen.'
    };
    throw new Error(messages[detail] || 'Die Anfrage konnte nicht abgeschlossen werden.');
  }
  return response.json();
}

function bind(form, action) {
  form.addEventListener('submit', async event => {
    event.preventDefault();
    const buttons = [...form.querySelectorAll('button')];
    buttons.forEach(button => { button.disabled = true; });
    try { await action(event); }
    catch (error) { status(error.message); }
    finally { buttons.forEach(button => { button.disabled = false; }); }
  });
}

function invitation(value) {
  const input = value.trim();
  if (/^[A-Za-z0-9_-]{43}$/.test(input)) return input;
  try {
    const fragment = new URL(input).hash.slice(1);
    const token = new URLSearchParams(fragment).get('invite');
    if (/^[A-Za-z0-9_-]{43}$/.test(token || '')) return token;
  } catch {}
  throw new Error('Gib einen gültigen Einladungslink oder Code ein.');
}

function showInvitation() {
  byId('invite').hidden = false;
  byId('recover').hidden = false;
  byId('code').value = fragment.get('invite') || '';
}

function repeatedPassword(first, repeat) {
  const password = byId(first).value;
  if (password !== byId(repeat).value) throw new Error('Die Passwörter stimmen nicht überein.');
  byId(first).value = byId(repeat).value = '';
  return password;
}

if (fragment.has('verify')) {
  byId('verify').hidden = false;
  bind(byId('verify'), async () => {
    const password = repeatedPassword('registration-password', 'registration-repeat');
    await post('auth/verify', { token: fragment.get('verify'), password });
    byId('verify').hidden = true;
    showInvitation();
    status('Registrierung abgeschlossen. Du kannst dich jetzt in Scripter anmelden.');
  });
} else if (fragment.has('reset')) {
  byId('reset').hidden = false;
  bind(byId('reset'), async () => {
    await post('auth/reset', { token: fragment.get('reset'), password: repeatedPassword('new-password', 'reset-repeat') });
    byId('reset').hidden = true;
    showInvitation();
    status('Passwort gespeichert. Du kannst dich jetzt wieder anmelden.');
  });
} else {
  showInvitation();
  const code = fragment.get('invite');
  if (/^[A-Za-z0-9_-]{43}$/.test(code || '')) {
    const url = new URL('scripter://invite');
    url.searchParams.set('server', location.origin);
    url.searchParams.set('invite', code);
    byId('open-scripter').href = url.href;
    byId('open-invitation').hidden = false;
  }
}

bind(byId('invite'), async () => {
  const code = invitation(byId('code').value);
  const credentials = { email: byId('email').value, password: byId('password').value };
  byId('password').value = '';
  const session = await post('auth/login', credentials);
  try {
    await post('invites/accept', { token: code }, session.token);
    byId('code').value = '';
    status('Einladung angenommen. Dein Konto ist Mitglied des Projekts.');
  } finally { await post('auth/logout', {}, session.token); }
});

bind(byId('recover'), async () => {
  await post('auth/reset/request', { email: byId('recovery-email').value });
  status('Wenn für diese Adresse eine Aktion möglich ist, erhältst du eine E-Mail.');
});
