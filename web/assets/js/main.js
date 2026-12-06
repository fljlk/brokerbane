// The shell: sign-in, the navigation with the person switcher and the approvals badge, the router, live updates.
import { api, connectEvents, disconnectEvents, onEvent, whenSignedOut } from './api.js';
import { h, replace, setZone } from './dom.js';
import { attempt, button, field, input, toast } from './ui.js';
import * as overview from './screens/overview.js';
import * as removals from './screens/removals.js';
import * as custom from './screens/custom.js';
import * as brokers from './screens/brokers.js';
import * as outbox from './screens/outbox.js';
import * as tasks from './screens/tasks.js';
import * as agent from './screens/agent.js';
import * as reports from './screens/reports.js';
import * as settings from './screens/settings.js';
import { vaultNotice } from './screens/vault.js';

const SCREENS = [
  ['overview', 'Overview', overview],
  ['removals', 'Removals', removals],
  ['custom', 'Custom removals', custom],
  ['brokers', 'Brokers', brokers],
  ['outbox', 'Outbox', outbox],
  ['tasks', 'Tasks', tasks],
  ['agent', 'Agent', agent],
  ['reports', 'Reports', reports],
  ['settings', 'Settings', settings],
];

const app = document.getElementById('app');
const store = { instance: null, cleanup: null, signedIn: false, vault: null };
const vaultBar = h('div', { class: 'vault-bar', id: 'vault-bar' });
app.before(vaultBar);

// The vault's state shows on every screen: a notice with an unlock form while it is locked.
async function refreshVault() {
  if (!store.signedIn) { replace(vaultBar); return null; }
  try { store.vault = await api.get('/api/vault'); } catch { return store.vault; }
  replace(vaultBar, vaultNotice(store.vault, async () => { await refreshVault(); route(); }));
  return store.vault;
}
setInterval(() => { if (store.signedIn) refreshVault(); }, 20000);

whenSignedOut(() => { if (store.signedIn) { store.signedIn = false; disconnectEvents(); refreshVault(); signIn(); } });

function parseHash() {
  const raw = location.hash.replace(/^#\/?/, '');
  const [path, query = ''] = raw.split('?');
  const parts = path.split('/').filter(Boolean).map(decodeURIComponent);
  return { parts, query: new URLSearchParams(query) };
}

export function navigate(path, query) {
  const q = query && [...new URLSearchParams(query)].length ? '?' + new URLSearchParams(query).toString() : '';
  const target = '#/' + path + q;
  if (location.hash === target) route(); else location.hash = target;
}

export function setQuery(query) {
  const { parts } = parseHash();
  const clean = Object.fromEntries(Object.entries(query).filter(([, v]) => v !== '' && v !== null && v !== undefined && v !== false));
  const q = new URLSearchParams(clean).toString();
  history.replaceState(null, '', '#/' + parts.map(encodeURIComponent).join('/') + (q ? '?' + q : ''));
}

async function refreshInstance() {
  store.instance = await api.get('/api/instance');
  setZone(store.instance.timezone);
  return store.instance;
}

// sign-in and first-run
async function signIn() {
  document.title = "Sign in | brokerbane";
  app.dataset.state = 'signin';
  let state;
  try { state = await api.get('/api/auth/state'); } catch (error) { replace(app, h('main', { class: 'signin', id: 'main' }, h('p', { role: 'alert' }, error.message))); return; }
  if (state.signed_in) { start(); return; }
  const password = input({ type: 'password', name: 'password', autocomplete: state.setup_needed ? 'new-password' : 'current-password', required: true, minlength: state.setup_needed ? 12 : null });
  const problem = h('p', { class: 'field__error', role: 'alert' });
  const form = h('form', { class: 'signin__form' },
    field(state.setup_needed ? 'Choose a password' : 'Password', password, state.setup_needed ? 'At least 12 characters. Anyone with it can act in your name here, so make it long. It also seals the stored mailbox password and model key: if you forget it, the only way back is a reset that discards them, and you enter them again.' : null),
    problem,
    button(state.setup_needed ? 'Set the password' : 'Sign in', null, { kind: 'primary', type: 'submit' }));
  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    problem.textContent = '';
    try {
      await api.post(state.setup_needed ? '/api/auth/setup' : '/api/auth/login', { password: password.value });
      start();
    } catch (error) { problem.textContent = error.message; password.focus(); }
  });
  replace(app, h('main', { class: 'signin', id: 'main' },
    h('div', { class: 'signin__card' },
      h('p', { class: 'wordmark' }, 'brokerbane'),
      h('h1', null, state.setup_needed ? 'Lock this instance first' : 'Welcome back'),
      h('p', { class: 'lead' }, state.setup_needed
        ? 'This server will hold your name, your letters and your mailbox password. Choose the password that opens it.'
        : 'Sign in to see where every broker stands.'),
      form)));
  password.focus();
}

async function start() {
  store.signedIn = true;
  try { await refreshInstance(); } catch (error) { toast(error.message, 'error'); return; }
  connectEvents();
  refreshVault();
  if (!location.hash || location.hash === '#/' || location.hash === '#') navigate(`p/${store.instance.people[0].id}/overview`);
  else route();
}

// the shell
function personId(parts) {
  const known = store.instance.people.map((p) => p.id);
  return parts[0] === 'p' && known.includes(parts[1]) ? parts[1] : known[0];
}

function shell(current, screen, sub = null) {
  const person = store.instance.people.find((p) => p.id === current);
  const pending = person.pending_approvals;
  const switcher = h('select', { class: 'input switcher__select', 'aria-label': 'Person' },
    store.instance.people.map((p) => h('option', { value: p.id, selected: p.id === current }, p.display_name)));
  switcher.addEventListener('change', () => navigate(`p/${switcher.value}/${screen}`));
  const menu = h('button', { type: 'button', class: 'btn btn--secondary menu-toggle', 'aria-expanded': 'false', 'aria-controls': 'nav' }, 'Menu');
  const nav = h('nav', { class: 'nav', id: 'nav', 'aria-label': 'Main' },
    h('ul', null, SCREENS.map(([key, label]) => h('li', null,
      h('a', { href: `#/p/${current}/${key}`, class: 'nav__link', 'aria-current': key === screen && !(key === 'settings' && sub) ? 'page' : null },
        h('span', null, label),
        key === 'agent' && pending ? h('span', { class: 'badge', 'aria-label': `${pending} waiting for your approval` }, String(pending)) : null),
      // while Settings is open, its pages are listed under it
      key === 'settings' && screen === 'settings' ? h('ul', { class: 'nav__sub', 'aria-label': 'Settings pages' }, settings.PAGES.map(([page, pageLabel], i) => h('li', null,
        i === 3 ? h('span', { class: 'nav__group' }, 'Whole instance') : null,
        h('a', { href: `#/p/${current}/settings/${page}`, class: 'nav__link nav__link--sub', 'aria-current': page === sub ? 'page' : null }, pageLabel)))) : null))));
  menu.addEventListener('click', () => {
    const open = app.classList.toggle('nav-open');
    menu.setAttribute('aria-expanded', String(open));
  });
  const signOut = button('Sign out', async () => { await attempt(() => api.post('/api/auth/logout')); store.signedIn = false; disconnectEvents(); refreshVault(); signIn(); }, { kind: 'quiet', small: true });
  const side = h('aside', { class: 'side' },
    h('div', { class: 'side__top' }, h('a', { href: `#/p/${current}/overview`, class: 'wordmark', 'aria-label': 'brokerbane, overview' }, 'brokerbane'), menu),
    h('div', { class: 'switcher' }, h('span', { class: 'switcher__label' }, 'Acting for'), switcher),
    nav,
    h('div', { class: 'side__foot' }, h('span', { class: 'autonomy' }, store.instance.autonomy === 'autonomous' ? 'Autonomous: sends without asking' : 'Asks before sending'), signOut));
  const main = h('main', { class: 'main', id: 'main', tabindex: '-1' });
  replace(app, side, main);
  app.dataset.state = 'ready';
  return { main, person };
}

async function route() {
  if (!store.signedIn || !store.instance) return;
  if (store.cleanup) { try { store.cleanup(); } catch { /* ignore */ } store.cleanup = null; }
  app.classList.remove('nav-open');
  const { parts, query } = parseHash();
  const current = personId(parts);
  const screen = SCREENS.some(([key]) => key === parts[2]) ? parts[2] : 'overview';
  const entry = SCREENS.find(([key]) => key === screen);
  const sub = screen === 'settings' ? settings.pageFor(parts.slice(3))[0] : null;
  const { main, person } = shell(current, screen, sub);
  document.title = `${sub ? settings.pageFor(parts.slice(3))[1] + ' | Settings' : entry[1]} | ${person.display_name} | brokerbane`;
  const ctx = {
    root: main, person, personId: current, params: parts.slice(3), query, store, navigate, setQuery,
    refreshInstance: async () => { await refreshInstance(); },
    refreshVault,
    base: `/api/p/${current}`,
  };
  try {
    store.cleanup = await entry[2].render(ctx) || null;
  } catch (error) {
    replace(main, h('p', { role: 'alert', class: 'failed' }, error.message));
  }
}

window.addEventListener('hashchange', route);
onEvent(async (event) => {
  if (event.type === 'approval' || event.type === 'reconnected') {
    try {
      const before = JSON.stringify(store.instance?.people.map((p) => p.pending_approvals));
      await refreshInstance();
      if (JSON.stringify(store.instance.people.map((p) => p.pending_approvals)) !== before) updateBadge();
    } catch { /* signed out */ }
  }
});

function updateBadge() {
  const { parts } = parseHash();
  const current = personId(parts);
  const person = store.instance.people.find((p) => p.id === current);
  const linkEl = app.querySelector('.nav__link[href$="/agent"]');
  if (!linkEl) return;
  linkEl.querySelector('.badge')?.remove();
  if (person.pending_approvals) linkEl.append(h('span', { class: 'badge', 'aria-label': `${person.pending_approvals} waiting for your approval` }, String(person.pending_approvals)));
}

signIn();
