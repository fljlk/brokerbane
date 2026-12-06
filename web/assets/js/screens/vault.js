// The vault: what holds the mailbox password and the model key. A panel for Settings, and the notice and unlock form
// that main.js shows on every screen while the vault is locked.
import { api } from '../api.js';
import { h, replace } from '../dom.js';
import { attempt, button, chip, dl, field, input, panel, region, select, toast } from '../ui.js';

// A password field and "Unlock". `done(state)` runs after the vault opened.
export function unlockForm({ done, label = 'Password' } = {}) {
  const password = input({ type: 'password', name: 'vault-password', autocomplete: 'current-password', required: true });
  const problem = h('p', { class: 'field__error', role: 'alert' });
  const form = h('form', { class: 'vault-unlock' }, field(label, password), button('Unlock', null, { kind: 'primary', type: 'submit' }), problem);
  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    problem.textContent = '';
    try {
      const state = await api.post('/api/vault/unlock', { password: password.value });
      password.value = '';
      toast('Unlocked. Anything that waited for it runs now.', 'ok');
      if (done) await done(state);
    } catch (error) { problem.textContent = error.message; password.focus(); }
  });
  return form;
}

// The notice under the top of every screen while the vault is locked.
export function vaultNotice(state, onChange) {
  if (!state || state.state !== 'locked') return null;
  const waiting = state.waiting ? ` ${state.waiting === 1 ? 'One job is' : `${state.waiting} jobs are`} waiting for it.` : '';
  return h('section', { class: 'vault-notice', 'aria-label': 'Vault locked' },
    h('div', { class: 'vault-notice__text' },
      h('strong', null, 'Vault locked.'),
      h('span', null, ` Your mailbox password and model key are sealed until you enter your password. Work that needs them waits; everything else carries on.${waiting}`)),
    unlockForm({ done: onChange, label: 'Sign-in password' }));
}

export function vaultPanel(ctx) {
  const body = h('div', { class: 'stack' });
  const load = () => region(body, () => api.get('/api/vault'), (state) => content(ctx, state, load), { rows: 3 });
  load();
  return panel('Vault', body);
}

function content(ctx, state, reload) {
  const changed = async () => { if (ctx.refreshVault) await ctx.refreshVault(); await reload(); };
  const idle = select(state.idle_options.map((o) => [o.key, o.label]), state.idle, { 'aria-label': 'Lock the vault' });
  idle.addEventListener('change', async () => {
    await attempt(() => api.put('/api/vault', { idle: idle.value }), idle.value === 'restart' ? 'The vault stays unlocked until the service restarts.' : 'Saved. The vault locks when it has not been used for that long.');
    await changed();
  });
  const unlocked = state.state === 'unlocked';
  const stateLine = h('p', null, 'State: ', unlocked ? chip('Unlocked', 'ok') : chip('Locked', 'person'),
    state.waiting ? ` ${state.waiting} job${state.waiting === 1 ? '' : 's'} waiting for it.` : '',
    h('span', { class: 'muted' }, unlocked ? ' The key is held in the server\'s memory.' : ' No secret can be read until you unlock it.'));
  const lockNow = unlocked ? button('Lock now', async () => { await attempt(() => api.post('/api/vault/lock'), 'Locked.'); await changed(); }) : null;
  return h('div', { class: 'stack' },
    stateLine,
    lockNow ? h('div', { class: 'row' }, lockNow) : unlockForm({ done: changed, label: 'Sign-in password' }),
    h('div', { class: 'grid-fields' }, field('Lock it again', idle, 'Scheduled sends and inbox reads need it open, so the default is to stay unlocked until the service restarts. Signing out of the last browser and "Lock now" always lock it.')),
    state.env_password_warning ? h('p', { class: 'callout callout--person', role: 'note' }, 'The sign-in password comes from the environment (BROKERBANE_PASSWORD). Anyone who can read the environment can open the vault, so here it is only as safe as a plain file.') : null,
    state.environment_secrets.length ? dl([['Kept outside the vault', h('ul', { class: 'plain-list' }, state.environment_secrets.map((e) =>
      h('li', null, `${e.name} (${e.variable}): set by the environment, ${e.note}. It cannot be changed here.`)))]]) : null,
    explanation());
}

function explanation() {
  return h('details', null, h('summary', null, 'What the vault protects, and what it does not'),
    h('div', { class: 'stack-s' },
      h('p', null, 'Your mailbox password, any mailbox sign-in token and the model key are kept in an encrypted file, opened with the key made from your sign-in password. The key is held in memory only while the vault is unlocked.'),
      h('ul', null,
        h('li', null, h('strong', null, 'Protected: '), 'someone who copies the data folder or a backup, or reads files on the running server. They get nothing usable.'),
        h('li', null, h('strong', null, 'Not protected: '), 'someone who controls the running server while the vault is unlocked can use the secrets, and while it is locked can capture your password the next time you type it.'),
        h('li', null, h('strong', null, 'The model provider '), 'never receives these secrets, only the details your letters need.'),
        h('li', null, h('strong', null, 'Hands-off mode '), 'stores no mailbox credential at all. It is the only mode in which a compromised server cannot reach your mailbox. Choose it under Mailbox.')),
      h('p', null, 'Changing your password keeps the secrets. If you forget it, no one can open the vault: the only way back is a reset that discards every stored secret, and you enter them again. Your letters and history are not affected.')));
}
