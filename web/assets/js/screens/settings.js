import { api } from '../api.js';
import { h, replace } from '../dom.js';
import { placeField } from '../placefield.js';
import { vaultPanel } from './vault.js';
import { attempt, button, checkbox, confirmDialog, failed, field, input, link, loading, pageHead, panel, select } from '../ui.js';
import { modelPanel } from './model.js';
import { classifierPanel } from './classifier.js';
import { mailPanel } from './mailbox.js';
import { limitsPanel } from './limits.js';
import { inboxPanel } from './inbox.js';

// Settings is split into pages, listed under Settings in the side navigation while it is open. The first three are about
// the person being edited, the others about the whole instance.
export const PAGES = [
  ['profile', 'Profile', 'Who the letters are from and how often their listings are checked.', true],
  ['mailbox', 'Mailbox', 'The mailbox letters go out from, and how many go out a day.', true],
  ['replies', 'Replies', "Reading brokers' replies from the mailbox, so requests move on by themselves.", true],
  ['model', 'Model', 'The language model the agent uses, the classifier that reads broker replies, and how much the agent may do without asking.', false],
  ['household', 'Household', 'The people this instance acts for.', false],
  ['security', 'Security', 'The vault that seals mailbox passwords and keys, the instance password and the time zone.', false],
];

export function pageFor(params) {
  return PAGES.find(([key]) => key === params[0]) || PAGES[0];
}

export async function render(ctx) {
  const { root, base, person, store } = ctx;
  const [key, label, lead, perPerson] = pageFor(ctx.params);
  const head = () => pageHead(label, perPerson ? `${lead} You are editing ${person.display_name}.` : `${lead} This applies to everyone on this instance.`);
  replace(root, head(), loading(4));
  let body;
  try {
    if (key === 'profile') {
      const { profile } = await api.get(`${base}/profile`);
      body = [profilePanel(ctx, profile, store), monitoringPanel(ctx, person)];
    } else if (key === 'mailbox') {
      body = [mailPanel(ctx, await api.get(`${base}/mail`)), limitsPanel(ctx)];
    } else if (key === 'replies') {
      body = [inboxPanel(ctx)];
    } else if (key === 'model') {
      const settings = await api.get('/api/settings');
      body = [modelPanel(ctx, settings, () => render(ctx)), classifierPanel(ctx), autonomyPanel(ctx, settings)];
    } else if (key === 'household') {
      body = [peoplePanel(ctx)];
    } else {
      body = [vaultPanel(ctx), instancePanel(ctx, await api.get('/api/settings'))];
    }
  } catch (error) { replace(root, failed(error, () => render(ctx))); return null; }
  replace(root, head(), h('div', { class: 'stack' }, ...body));
  return null;
}

function profilePanel(ctx, profile, store) {
  const p = profile || {};
  const f = {
    name: input({ name: 'name', autocomplete: 'name', value: p.name || '', required: true }),
    email: input({ name: 'email', type: 'email', autocomplete: 'email', value: p.email || '', required: true }),
    email2: input({ name: 'email2', type: 'email', autocomplete: 'off', value: p.email2 || '' }),
    place: select([['', 'Choose where you live'], ...store.instance.places.map((pl) => [pl.key, `${pl.label} (${pl.law})`])], p.place || '', { name: 'place', required: true }),
  };
  const where = placeField({ profile: p, lawSelect: f.place });
  const form = h('form', { class: 'stack-s' },
    h('div', { class: 'grid-fields' },
      field('Full legal name', f.name, 'As brokers file you.'), field('Email address', f.email, 'Brokers reply here, and letters are sent from it.'),
      field('Another email they may hold', f.email2, 'Optional.')),
    where.el,
    h('p', { class: 'muted' }, 'Brokers get your name, email addresses and city. Never a street address, a birthday or an ID: brokerbane does not ask for them.'),
    button(profile ? 'Save my details' : 'Save and start', null, { kind: 'primary', type: 'submit' }));
  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    if (!where.check()) return;
    const body = { ...Object.fromEntries(Object.entries(f).map(([k, el]) => [k, el.value.trim()])), ...where.values() };
    await attempt(() => api.put(`${ctx.base}/profile`, body), 'Saved. Letters will be written with these details.');
  });
  return panel('Who the letters are from', form, { lead: !profile });
}

function monitoringPanel(ctx, person) {
  const on = checkbox('Ask brokers again after they say deleted', person.monitoring);
  const days = input({ type: 'number', min: 30, max: 365, value: person.reinterval_days, inputmode: 'numeric' });
  const email = checkbox('Email me the monthly report (to my own address, from my own mailbox)', person.report_email);
  const form = h('form', { class: 'stack-s' },
    h('p', null, 'Brokers buy the same data again after deleting it. With monitoring on, brokerbane writes to them again once this many days have passed since the last letter.'),
    on.el, field('Days between requests (30 to 365)', days), email.el, button('Save', null, { kind: 'primary', type: 'submit' }));
  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    const saved = await attempt(() => api.patch(`/api/people/${person.id}`, { monitoring: on.box.checked, reinterval_days: Number(days.value), report_email: email.box.checked }), 'Saved.');
    if (saved) await ctx.refreshInstance();
  });
  return panel('Monitoring and reports', form);
}

function autonomyPanel(ctx, settings) {
  const ask = h('input', { type: 'radio', name: 'autonomy', value: 'ask', checked: settings.autonomy === 'ask', class: 'check' });
  const auto = h('input', { type: 'radio', name: 'autonomy', value: 'autonomous', checked: settings.autonomy === 'autonomous', class: 'check' });
  const form = h('form', { class: 'stack-s' },
    h('fieldset', { class: 'choices' }, h('legend', null, 'How much may the agent and the tasks do alone?'),
      h('label', { class: 'choice' }, ask, h('span', null, h('strong', null, 'Ask me first'), h('span', { class: 'muted' }, 'Sending, recording something on my behalf and changing my details wait for my approval. Recommended.'))),
      h('label', { class: 'choice' }, auto, h('span', null, h('strong', null, 'Autonomous'), h('span', { class: 'muted' }, 'Letters go out without asking. Changing my details still waits for me.')))),
    button('Save', null, { kind: 'primary', type: 'submit' }));
  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    const value = auto.checked ? 'autonomous' : 'ask';
    if (value === 'autonomous' && settings.autonomy !== 'autonomous') {
      const yes = await confirmDialog({ title: 'Let brokerbane send without asking?', confirm: 'Switch autonomy on',
        body: h('p', null, 'Scheduled tasks and the agent will send legal letters in your name, from your mailbox, without waiting for you. Each broker is still written to once per request, and nothing is sent that brokerbane did not write.') });
      if (!yes) { ask.checked = true; return; }
    }
    const saved = await attempt(() => api.put('/api/settings', { autonomy: value }), 'Saved.');
    if (saved) { await ctx.refreshInstance(); render(ctx); }
  });
  return panel('Autonomy', form);
}

function peoplePanel(ctx) {
  const name = input({ placeholder: 'Their name in the switcher', autocomplete: 'off' });
  const people = ctx.store.instance.people;
  const form = h('form', { class: 'submit-row' }, field('Add someone', name), button('Add', null, { type: 'submit' }));
  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    const added = await attempt(() => api.post('/api/people', { display_name: name.value }), (p) => `${p.display_name} added. Their letters go out in their own name, from their own mailbox.`);
    if (added) { await ctx.refreshInstance(); render(ctx); }
  });
  return panel('Household', h('div', { class: 'stack-s' },
    h('p', null, 'Up to 10 people. Each has their own details, mailbox, requests and history. Everyone here shares this instance\'s password.'),
    h('ul', { class: 'people' }, people.map((p) => h('li', { class: 'row row--between' }, h('span', null, p.display_name),
      people.length > 1 ? button('Remove', async () => {
        const yes = await confirmDialog({ title: `Remove ${p.display_name}?`, typed: p.display_name, confirm: 'Remove for good', kind: 'secondary',
          body: h('p', null, 'This deletes their details, letters, history and stored mailbox password from this instance. Letters already sent stay sent.') });
        if (yes) { const done = await attempt(() => api.post(`/api/people/${p.id}/remove`, { confirm_name: p.display_name }), 'Removed.'); if (done) { await ctx.refreshInstance(); ctx.navigate(`p/${ctx.store.instance.people[0].id}/settings`); } }
      }, { kind: 'quiet', small: true }) : null))),
    form));
}

function instancePanel(ctx, settings) {
  const zone = input({ value: settings.timezone, disabled: settings.timezone_locked, autocomplete: 'off', placeholder: 'Europe/Paris' });
  const current = input({ type: 'password', autocomplete: 'current-password' });
  const next = input({ type: 'password', autocomplete: 'new-password', minlength: 12 });
  const zoneForm = h('form', { class: 'submit-row' }, field('Time zone', zone, settings.timezone_locked ? 'Set by the environment.' : 'Schedules run in this zone, for example Europe/Paris or America/New_York.'),
    settings.timezone_locked ? null : button('Save', null, { type: 'submit' }));
  zoneForm.addEventListener('submit', async (event) => { event.preventDefault(); const ok = await attempt(() => api.put('/api/settings', { timezone: zone.value.trim() }), 'Saved.'); if (ok) await ctx.refreshInstance(); });
  const passForm = settings.password_from_env ? h('p', { class: 'muted' }, 'The password is set by the environment (BROKERBANE_PASSWORD).')
    : h('form', { class: 'stack-s' }, h('div', { class: 'grid-fields' }, field('Current password', current), field('New password', next, 'At least 12 characters. Every other signed-in browser is signed out.')),
      button('Change the password', null, { type: 'submit' }));
  if (!settings.password_from_env) {
    passForm.addEventListener('submit', async (event) => {
      event.preventDefault();
      const ok = await attempt(() => api.post('/api/auth/password', { current: current.value, new: next.value }), 'Password changed. Other browsers are signed out.');
      if (ok) { current.value = ''; next.value = ''; }
    });
  }
  return panel('This instance', h('div', { class: 'stack' }, zoneForm, passForm,
    h('p', { class: 'muted' }, 'brokerbane is built on ', link('f*ck_data_brokers', 'https://github.com/gary23w/f-ck_data_brokers', { external: true }),
      ' (MIT). You send the letters, in your own name; using it means accepting its policy.')));
}
