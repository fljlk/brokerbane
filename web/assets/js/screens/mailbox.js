// The Mailbox section of Settings: which provider the address belongs to, how it signs in, the credential that method
// needs, Microsoft's device-code sign-in, the Proton Bridge certificate, servers for unknown providers and a test.
import { api } from '../api.js';
import { h, replace } from '../dom.js';
import { attempt, button, checkbox, chip, confirmDialog, empty, field, input, link, panel, region, select } from '../ui.js';

const ENTRA_APPS = 'https://portal.azure.com/#view/Microsoft_AAD_RegisteredApps/ApplicationsListBlade';
const GUIDE = 'https://github.com/fljlk/brokerbane/blob/main/docs/microsoft-sign-in.md';
const ADVICE = 'Advice: a mailbox you use only for brokerbane keeps your own mail out of reach.';

export function mailPanel(ctx, mail) {
  const body = h('div', { class: 'stack' });
  const section = panel('Mailbox', body);
  const load = () => region(body, () => Promise.all([api.get(`${ctx.base}/mail/provider`), api.get('/api/mail/providers')]),
    ([info, listing]) => view(ctx, info, listing.providers, load, section), { rows: 5 });
  load();
  return section;
}

function view(ctx, info, providers, reload, section) {
  if (!info.email) {
    return empty('Save your details above first. brokerbane picks the mailbox settings from your email address.');
  }
  const state = { provider: info.saved.provider || '', method: info.method, found: null };
  const root = h('div', { class: 'stack' });
  const draw = () => replace(root, ...blocks(ctx, info, providers, state, reload, draw, section));
  draw();
  return root;
}

function blocks(ctx, info, providers, state, reload, draw, section) {
  const chosen = providers.find((p) => p.id === (state.provider || info.detected)) || null;
  const methods = chosen ? Object.keys(chosen.methods) : ['app_password'];
  if (!methods.includes(state.method)) state.method = chosen ? chosen.auth : 'app_password';
  const method = chosen ? chosen.methods[state.method] : null;
  return [
    providerBlock(info, providers, chosen, methods, state, draw),
    info.handsoff ? h('p', { class: 'callout callout--ok', role: 'note' }, 'Hands-off mode is on: no mailbox credential is stored here. Letters are sent by hand from the Outbox.') : null,
    method && method.note ? h('p', { class: 'callout callout--person', role: 'note' }, method.note) : null,
    method ? stepsBlock(method) : null,
    state.method === 'manual' || info.handsoff ? null : credentialBlock(ctx, info, chosen, state, reload, section),
    limitsBlock(info, method),
    testBlock(ctx, info, state, reload),
    adviceBlock(ctx, info, reload),
  ];
}

function providerBlock(info, providers, chosen, methods, state, draw) {
  const pick = select([['', info.detected ? `Detected from my address: ${providers.find((p) => p.id === info.detected).name}` : 'Not in the list: I will give the servers'],
    ...providers.map((p) => [p.id, p.name])], state.provider, { name: 'provider' });
  pick.addEventListener('change', () => { state.provider = pick.value; state.method = ''; draw(); });
  const how = methods.length > 1 ? select(methods.map((m) => [m, chosen.methods[m].label]), state.method, { name: 'method' }) : null;
  if (how) how.addEventListener('change', () => { state.method = how.value; draw(); });
  return h('section', { class: 'mail-block' },
    h('h3', null, 'Provider and sign-in'),
    h('p', null, chosen ? ['Your address is with ', h('strong', null, chosen.name), state.method === 'manual' ? ', which cannot be used by other programs.' : '.']
      : `${info.domain} is not a provider brokerbane knows. Give its servers below, or let brokerbane look them up.`),
    h('div', { class: 'grid-fields' }, field('Provider', pick, 'Change this only if brokerbane guessed wrong, for example a Proton account on your own domain.'),
      how ? field('How to sign in', how) : null));
}

function stepsBlock(method) {
  return h('section', { class: 'mail-block' },
    h('h3', null, method.label),
    h('ol', { class: 'steps' }, method.steps.map((step) => h('li', null, step))),
    h('ul', { class: 'plain-list' }, method.links.map((l) => h('li', null, link(l.label, l.url, { external: true })))));
}

function credentialBlock(ctx, info, chosen, state, reload, section) {
  const method = state.method;
  if (method === 'oauth_microsoft') return microsoftBlock(ctx, info, reload, section);
  const secretLabel = chosen ? chosen.methods[method].secret_label : 'App password';
  const source = method === 'bridge' ? info.sources.bridge : method === 'token' ? info.sources.token : info.sources.app_password;
  const secret = input({ type: 'password', name: 'secret', autocomplete: 'off', placeholder: source ? 'stored: type to replace' : `paste the ${secretLabel.toLowerCase()}` });
  const host = input({ value: (method === 'bridge' ? info.saved.smtp_host : info.servers.smtp_host) || (method === 'bridge' ? '127.0.0.1' : ''), autocomplete: 'off', name: 'host' });
  const smtpPort = input({ type: 'number', inputmode: 'numeric', value: info.servers.smtp_port || '' });
  const imapHost = input({ value: info.servers.imap_host || '', autocomplete: 'off' });
  const imapPort = input({ type: 'number', inputmode: 'numeric', value: info.servers.imap_port || '' });
  const imapSecurity = select([['ssl', 'Encrypted from the start (SSL)'], ['starttls', 'Upgraded (STARTTLS)']], info.servers.imap_security || 'ssl');
  const user = input({ value: info.saved.smtp_user || '', autocomplete: 'off', placeholder: 'your email address' });
  const fromEnv = source === 'environment';
  const unknown = !chosen;
  const own = unknown || method === 'bridge';
  const finder = unknown ? findButton(ctx, state, { host, smtpPort, imapHost, imapPort, imapSecurity, user }) : null;
  const form = h('form', { class: 'stack-s' }, h('h3', null, 'Credential'),
    h('p', null, 'Status: ', fromEnv ? chip('set by the environment', 'cool') : source ? chip('stored in the vault', 'ok') : chip('not set', 'neutral')),
    own ? h('div', { class: 'grid-fields' },
      field(method === 'bridge' ? 'Bridge address' : 'Sending server (SMTP)', host, method === 'bridge' ? 'Where Proton Mail Bridge runs. From a container, the host computer\'s address.' : undefined),
      field('Sending port', smtpPort, method === 'bridge' ? 'Bridge default: 1025.' : '587 upgrades to encryption; 465 is encrypted from the start.'),
      unknown ? field('Reading server (IMAP)', imapHost) : null,
      field('Reading port', imapPort, method === 'bridge' ? 'Bridge default: 1143.' : 'Usually 993.'),
      field('Reading security', imapSecurity),
      unknown ? field('Sign in as', user, 'Leave empty to use your email address.') : null) : null,
    unknown ? null : serversLine(info),
    fromEnv ? null : field(secretLabel, secret, 'Kept in the encrypted vault. It is never shown again and never sent to a model.'),
    method === 'bridge' ? fingerprintLine(info) : null,
    h('div', { class: 'row' },
      button('Save', null, { kind: 'primary', type: 'submit' }), finder,
      source === 'stored' ? button('Remove it', async () => {
        if (await confirmDialog({ title: 'Remove the stored credential?', body: h('p', null, 'Sending and reading from here stop until you add one again.'), confirm: 'Remove', kind: 'secondary' })) {
          const body = method === 'app_password' ? { remove_password: true } : { remove_credential: method };
          await attempt(() => api.put(`${ctx.base}/mail`, body), 'Removed.'); reload();
        }
      }, { kind: 'quiet' }) : null));
  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    const body = { provider: state.provider && state.provider !== info.detected ? state.provider : null, method };
    if (own) {
      Object.assign(body, { smtp_host: host.value.trim(), smtp_port: smtpPort.value ? Number(smtpPort.value) : null, imap_port: imapPort.value ? Number(imapPort.value) : null,
        imap_security: imapSecurity.value, smtp_ssl: Number(smtpPort.value) === 465 || (state.found && state.found.smtp_ssl) || null, smtp_user: user.value.trim() || null });
      body.imap_host = method === 'bridge' ? host.value.trim() : imapHost.value.trim();
    } else {
      Object.assign(body, { smtp_host: null, smtp_port: null, imap_host: null, imap_port: null, imap_security: null, smtp_ssl: null });
    }
    if (secret.value) body[method === 'app_password' ? 'password' : method === 'bridge' ? 'bridge_password' : 'token'] = secret.value;
    if (await attempt(() => api.put(`${ctx.base}/mail`, body), 'Saved.')) { secret.value = ''; reload(); }
  });
  return h('section', { class: 'mail-block' }, form);
}

function serversLine(info) {
  const s = info.servers;
  return h('p', { class: 'muted' }, s.smtp_host ? ['Sending through ', h('span', { class: 'measured' }, `${s.smtp_host}:${s.smtp_port}`),
    s.imap_host ? [' and reading through ', h('span', { class: 'measured' }, `${s.imap_host}:${s.imap_port}`), '.'] : '. This provider offers no way to read mail from here: paste replies instead.'] : null);
}

function findButton(ctx, state, f) {
  return button('Find the servers', async () => {
    const yes = await confirmDialog({ title: 'Look up this provider?', confirm: 'Look it up', kind: 'primary',
      body: h('p', null, 'Only the part of your address after the @ is sent, first to Thunderbird\'s public provider list and then to the provider\'s own address. Nothing else leaves this computer.') });
    if (!yes) return;
    const found = await attempt(() => api.post(`${ctx.base}/mail/find`, {}));
    if (!found) return;
    if (!found.found) { await attempt(() => Promise.reject(new Error(found.reason))); return; }
    const s = found.settings;
    state.found = s;
    f.host.value = s.smtp_host || ''; f.smtpPort.value = s.smtp_port || ''; f.imapHost.value = s.imap_host || ''; f.imapPort.value = s.imap_port || '';
    if (s.imap_security) f.imapSecurity.value = s.imap_security;
    if (s.smtp_user) f.user.value = s.smtp_user;
    await attempt(async () => true, `Found through ${found.source}. Check the servers, add the password and press Save.${s.oauth_only ? ' This provider seems to take only its own sign-in, which brokerbane cannot do.' : ''}`);
  }, { kind: 'secondary' });
}

function fingerprintLine(info) {
  const fp = info.bridge.fingerprint;
  return h('div', { class: 'stack-s' },
    fp ? h('p', null, 'Bridge\'s certificate is pinned: ', h('span', { class: 'fingerprint' }, fp.match(/.{1,2}/g).join(':')))
      : h('p', { class: 'muted' }, 'Bridge makes its own certificate. The first test records its fingerprint, and from then on only that one is trusted.'));
}

function microsoftBlock(ctx, info, reload, section) {
  const ms = info.microsoft;
  const status = h('div', { 'aria-live': 'polite', class: 'stack-s' });
  const reading = checkbox('Also let brokerbane read replies in this mailbox', ms.inbox);
  let timer = null;
  const stop = () => { if (timer) { clearTimeout(timer); timer = null; } };
  const poll = async () => {
    if (!section.isConnected) return;
    let next;
    try { next = await api.get(`${ctx.base}/mail/oauth/status`); } catch { timer = setTimeout(poll, 5000); return; }
    if (next.state === 'pending') { paint(next); timer = setTimeout(poll, Math.max(2, Math.min(next.interval || 5, 10)) * 1000); } else { stop(); reload(); }
  };
  const paint = (s) => replace(status,
    h('p', null, 'On any device, open ', link(s.verification_uri.replace(/^https?:\/\//, ''), s.verification_uri, { external: true }), ' and type this code:'),
    h('p', { class: 'device-code', role: 'status' }, s.user_code),
    h('p', { class: 'muted' }, `Waiting for you to approve. The code works for ${Math.max(1, Math.round(s.expires_in / 60))} more minutes.`),
    button('Cancel', async () => { stop(); await attempt(() => api.post(`${ctx.base}/mail/oauth/disconnect`)); reload(); }, { kind: 'quiet' }));
  const connect = button(ms.state === 'sign_in_again' ? 'Sign in again' : 'Connect with Microsoft', async () => {
    const started = await attempt(() => api.post(`${ctx.base}/mail/oauth/start`, { inbox: reading.box.checked }));
    if (started) { paint(started); stop(); timer = setTimeout(poll, Math.max(2, started.interval || 5) * 1000); }
  }, { kind: 'primary' });
  if (!ms.configured) {
    return h('section', { class: 'mail-block' }, h('h3', null, 'Microsoft sign-in is not set up on this server'),
      h('p', null, 'Signing in to Outlook.com needs a free app registered at Microsoft, once, by whoever runs this server. Everything else in brokerbane keeps working; until then send letters by hand from the Outbox.'),
      h('ol', { class: 'steps' },
        h('li', null, 'In Microsoft Entra, register a new app: accounts type "Personal Microsoft accounts only".'),
        h('li', null, 'Under Authentication, allow public client flows. Create no secret.'),
        h('li', null, 'Under API permissions, add the Microsoft Graph delegated permissions Mail.Send, Mail.Read, User.Read and offline_access.'),
        h('li', null, 'Set BROKERBANE_MS_CLIENT_ID to the Application (client) ID and restart brokerbane. No secret is needed.')),
      h('p', null, 'A personal Microsoft account first needs an Azure directory of its own; ', link('the step-by-step guide', GUIDE, { external: true }), ' covers it.'),
      link('Open app registrations', ENTRA_APPS, { external: true }));
  }
  if (ms.state === 'pending') { paint(ms); timer = setTimeout(poll, 3000); }
  return h('section', { class: 'mail-block' }, h('h3', null, 'Microsoft account'),
    h('p', null, 'Status: ', ms.state === 'connected' ? chip('connected', 'ok') : ms.state === 'sign_in_again' ? chip('sign in again', 'person') : chip('not connected', 'neutral')),
    ms.state === 'sign_in_again' ? h('p', { class: 'callout callout--person', role: 'alert' }, ms.message + ' Automatic sending for this mailbox is paused until you do.') : null,
    ms.state === 'connected' && ms.account ? h('p', null, 'Signed in as ', h('strong', null, ms.account), '.') : null,
    // Graph sends from the account that approved, whatever the letter says: a different address is worth knowing now
    ms.state === 'connected' && ms.account && info.email && ms.account.toLowerCase() !== info.email.toLowerCase()
      ? h('p', { class: 'callout callout--person', role: 'alert' }, `That is not ${info.email}, the address on the letters. Microsoft sends from the account that signed in, so letters may be refused or go out from ${ms.account}. Disconnect and sign in with ${info.email}, or change the address in Profile.`) : null,
    ['pending', 'connected'].includes(ms.state) ? null : reading.el,
    status,
    ms.state === 'pending' ? null : h('div', { class: 'row' }, ms.state === 'connected' ? null : connect,
      ms.state === 'connected' ? button('Disconnect', async () => {
        if (await confirmDialog({ title: 'Disconnect Microsoft?', confirm: 'Disconnect', kind: 'secondary', body: h('p', null, 'The saved sign-in is deleted here. Sending and reading from this mailbox stop until you connect again.') })) {
          await attempt(() => api.post(`${ctx.base}/mail/oauth/disconnect`), 'Disconnected.'); reload();
        }
      }, { kind: 'secondary' }) : null));
}

function limitsBlock(info, method) {
  const caps = method ? method.caps : info.caps;
  const ceiling = method ? method.ceiling : info.ceiling;
  return h('section', { class: 'mail-block' }, h('h3', null, 'How many letters a day'),
    h('p', null, 'Every letter goes to a new address with near-identical text, which is exactly what spam filters look for, so brokerbane starts well below what the provider allows: ',
      h('strong', null, `${caps.day} a day and ${caps.week} a week`), ` for this mailbox (half that for the first 14 days). You can raise it up to ${ceiling} a day, after a warning.`));
}

function testBlock(ctx, info, state, reload) {
  const result = h('div', { 'aria-live': 'polite', class: 'stack-s' });
  // ticked when Microsoft granted reading: then a test of sending alone proves too little
  const reading = checkbox('Also check the reading server', Boolean(info.microsoft && info.microsoft.inbox));
  const show = (r) => {
    if (!r) { replace(result); return; }
    const parts = [h('p', { class: r.ok ? 'ok-text' : 'bad-text' }, r.message)];
    if (r.kind === 'pin_changed') {
      parts.push(h('p', { class: 'callout callout--person' }, 'Pinned: ', h('span', { class: 'fingerprint' }, (info.bridge.fingerprint || '').match(/.{1,2}/g)?.join(':') || 'none'), h('br'),
        'Now shown: ', h('span', { class: 'fingerprint' }, r.fingerprint.match(/.{1,2}/g).join(':'))));
      parts.push(button('Trust the new certificate', async () => {
        if (await attempt(() => api.post(`${ctx.base}/mail/bridge/confirm`, { fingerprint: r.fingerprint }), 'The new certificate is trusted.')) reload();
      }, { kind: 'primary' }));
    }
    if (!r.ok && r.links && r.links.length) parts.push(h('ul', { class: 'plain-list' }, r.links.slice(0, 3).map((l) => h('li', null, link(l.label, l.url, { external: true })))));
    if (r.ok && r.fingerprint) parts.push(h('p', { class: 'muted' }, 'Certificate fingerprint: ', h('span', { class: 'fingerprint' }, r.fingerprint.match(/.{1,2}/g).join(':'))));
    replace(result, ...parts);
  };
  return h('section', { class: 'mail-block' }, h('h3', null, 'Check that it works'),
    h('p', null, 'Signs in and stops. Nothing is sent and nothing is read.'),
    info.provider && info.method === 'manual' ? null : reading.el,
    h('div', { class: 'row' }, button('Test the connection', async () => {
      replace(result, h('p', { class: 'muted' }, 'Testing…'));
      const r = await attempt(() => api.post(`${ctx.base}/mail/test`, { inbox: reading.box.checked }));
      show(r);
      if (r && r.ok && info.method === 'bridge') reload();
    }, { kind: 'primary' })),
    result);
}

function adviceBlock(ctx, info, reload) {
  const hands = checkbox('Hands-off mode: store no mailbox credential at all', info.handsoff);
  hands.box.addEventListener('change', async () => {
    const on = hands.box.checked;
    const yes = !on || await confirmDialog({ title: 'Turn on hands-off mode?', confirm: 'Delete the credentials', kind: 'secondary',
      body: h('p', null, 'Every mailbox credential stored for this person is deleted. brokerbane keeps writing letters and you send each one by hand from the Outbox.') });
    if (!yes) { hands.box.checked = false; return; }
    if (await attempt(() => api.put(`${ctx.base}/mail`, { handsoff: on }), on ? 'Hands-off mode is on.' : 'Hands-off mode is off.')) reload(); else hands.box.checked = !on;
  });
  return h('section', { class: 'mail-block' }, h('h3', null, 'Which credential is safest'),
    h('p', null, 'From safest to least safe:'),
    h('ol', { class: 'steps' },
      h('li', null, h('strong', null, 'Hands-off: '), 'nothing is stored. You send each letter yourself and paste replies.'),
      h('li', null, h('strong', null, 'A scoped token: '), 'Outlook\'s send-only sign-in or a Proton SMTP token. It can do little and you can revoke it from your account page.'),
      h('li', null, h('strong', null, 'An app password: '), 'revocable and separate from your account password, but it opens the whole mailbox.')),
    h('p', { class: 'muted' }, ADVICE + ' The vault section below says what is protected when something is stored.'),
    hands.el);
}
