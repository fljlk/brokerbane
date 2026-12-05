import { api } from '../api.js';
import { h, replace } from '../dom.js';
import { attempt, button, checkbox, chip, confirmDialog, failed, field, input, link, loading, pageHead, panel, select } from '../ui.js';

export async function render(ctx) {
  const { root, base, person, store } = ctx;
  replace(root, pageHead('Settings', `Who the letters are from, how they go out, and how much the agent may do on its own. You are editing ${person.display_name}.`), loading(6));
  let profile; let mail; let settings;
  try {
    [{ profile }, mail, settings] = await Promise.all([api.get(`${base}/profile`), api.get(`${base}/mail`), api.get('/api/settings')]);
  } catch (error) { replace(root, failed(error, () => render(ctx))); return null; }
  replace(root, pageHead('Settings', `Who the letters are from, how they go out, and how much the agent may do on its own. You are editing ${person.display_name}.`),
    h('div', { class: 'stack' },
      profilePanel(ctx, profile, store),
      mailPanel(ctx, mail),
      monitoringPanel(ctx, person),
      modelPanel(ctx, settings),
      autonomyPanel(ctx, settings),
      peoplePanel(ctx),
      instancePanel(ctx, settings)));
  return null;
}

function profilePanel(ctx, profile, store) {
  const p = profile || {};
  const f = {
    name: input({ name: 'name', autocomplete: 'name', value: p.name || '', required: true }),
    email: input({ name: 'email', type: 'email', autocomplete: 'email', value: p.email || '', required: true }),
    email2: input({ name: 'email2', type: 'email', autocomplete: 'off', value: p.email2 || '' }),
    city: input({ name: 'city', autocomplete: 'address-level2', value: p.city || '' }),
    region: input({ name: 'region', autocomplete: 'address-level1', value: p.region || '' }),
    country: input({ name: 'country', autocomplete: 'country-name', value: p.country || '' }),
    place: select([['', 'Choose where you live'], ...store.instance.places.map((pl) => [pl.key, `${pl.label} (${pl.law})`])], p.place || '', { name: 'place', required: true }),
  };
  const form = h('form', { class: 'stack-s' },
    h('div', { class: 'grid-fields' },
      field('Full legal name', f.name, 'As brokers file you.'), field('Email address', f.email, 'Brokers reply here, and letters are sent from it.'),
      field('Another email they may hold', f.email2, 'Optional.'), field('City', f.city), field('State or region', f.region), field('Country', f.country),
      field('Where you live', f.place, 'Decides which law the letters quote.')),
    h('p', { class: 'muted' }, 'Brokers get your name, email addresses and city. Never a street address, a birthday or an ID: brokerbane does not ask for them.'),
    button(profile ? 'Save my details' : 'Save and start', null, { kind: 'primary', type: 'submit' }));
  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    const body = Object.fromEntries(Object.entries(f).map(([k, el]) => [k, el.value.trim()]));
    await attempt(() => api.put(`${ctx.base}/profile`, body), 'Saved. Letters will be written with these details.');
  });
  return panel('Who the letters are from', form, { lead: !profile });
}

function mailPanel(ctx, mail) {
  const password = input({ type: 'password', name: 'app-password', autocomplete: 'off', placeholder: mail.password_source ? 'stored: type to replace' : 'paste the app password' });
  const host = input({ value: mail.smtp_host || '', placeholder: 'chosen from your address when known', autocomplete: 'off' });
  const port = input({ type: 'number', value: mail.smtp_port || '', placeholder: '587', inputmode: 'numeric' });
  const imap = input({ value: mail.imap_host || '', placeholder: 'chosen from the sending server', autocomplete: 'off' });
  const fromEnv = mail.password_source === 'environment';
  const form = h('form', { class: 'stack-s' },
    h('p', null, 'To send letters and read replies from here, brokerbane signs in to your own mailbox with an app password, which you create in your email account\'s security settings. Without one, send each letter from your mail app; the outbox has a button for each.'),
    h('p', null, 'Status: ', fromEnv ? chip('set by the environment', 'cool') : mail.password_source ? chip('stored', 'ok') : chip('none', 'neutral')),
    fromEnv ? null : field('App password', password, 'Kept in a file only this server can read. It is never shown again, never sent to a model.'),
    h('details', null, h('summary', null, 'Mail server settings for providers brokerbane does not know'),
      h('div', { class: 'grid-fields' }, field('Sending server (SMTP)', host), field('Port', port, '465 for servers that only take encrypted connections.'), field('Reading server (IMAP)', imap))),
    h('div', { class: 'row' }, button('Save', null, { kind: 'primary', type: 'submit' }),
      mail.password_source === 'stored' ? button('Remove the password', async () => {
        if (await confirmDialog({ title: 'Remove the app password?', body: h('p', null, 'Sending and inbox reading from here stop until you add one again.'), confirm: 'Remove', kind: 'secondary' })) {
          await attempt(() => api.put(`${ctx.base}/mail`, { remove_password: true }), 'Removed.'); render(ctx);
        }
      }, { kind: 'quiet' }) : null));
  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    const body = { smtp_host: host.value.trim(), smtp_port: port.value ? Number(port.value) : null, imap_host: imap.value.trim() };
    if (password.value) body.password = password.value;
    const saved = await attempt(() => api.put(`${ctx.base}/mail`, body), 'Saved.');
    if (saved) { password.value = ''; render(ctx); }
  });
  return panel('Mailbox', form);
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

function modelPanel(ctx, settings) {
  const llm = settings.llm;
  const locked = new Set(llm.locked || []);
  const preset = select([['', 'Choose a provider'], ...settings.presets.map((p) => [p.id, p.name])], llm.preset || '', { name: 'preset', disabled: locked.size === 3 });
  const kind = select([['openai', 'OpenAI-compatible API'], ['anthropic', 'Anthropic Messages API']], llm.kind || 'openai', { disabled: locked.has('kind') });
  const url = input({ type: 'url', value: llm.base_url || '', placeholder: 'https://… or http://localhost:11434/v1', disabled: locked.has('base_url'), autocomplete: 'off' });
  const model = input({ value: llm.model || '', placeholder: 'model name', disabled: locked.has('model'), autocomplete: 'off' });
  const key = input({ type: 'password', autocomplete: 'off', placeholder: llm.key_set ? 'stored: type to replace' : 'API key, if the provider needs one', disabled: llm.key_source === 'environment' });
  const result = h('p', { 'aria-live': 'polite' });
  const disclosure = h('p', { class: ['callout', llm.local ? 'callout--ok' : 'callout--person'] }, llm.disclosure || 'Choose a provider to see who would receive your details.');
  preset.addEventListener('change', () => {
    const p = settings.presets.find((x) => x.id === preset.value);
    if (!p) return;
    if (!locked.has('kind')) kind.value = p.kind;
    if (!locked.has('base_url')) url.value = p.base_url;
    if (!locked.has('model')) model.placeholder = p.model_placeholder || 'model name';
  });
  const values = () => ({ preset: preset.value || undefined, kind: kind.value, base_url: url.value.trim(), model: model.value.trim(), ...(key.value ? { api_key: key.value } : {}) });
  const form = h('form', { class: 'stack-s' },
    h('p', null, 'The agent needs a language model it can call tools with. Any OpenAI-compatible endpoint works (OpenAI, OpenRouter, Groq, Mistral, Together, Ollama, LM Studio, vLLM, llama.cpp), and so does the Anthropic API. A local model keeps your details on your network.'),
    h('div', { class: 'grid-fields' }, field('Provider', preset), field('Kind', kind), field('Address', url), field('Model', model), field('API key', key, llm.key_source === 'environment' ? 'Set by the environment.' : 'Kept in a file only this server can read. Never shown again.')),
    locked.size ? h('p', { class: 'muted' }, 'Some values are set by the environment and cannot be changed here.') : null,
    disclosure,
    h('div', { class: 'row' },
      button('Test the connection', async () => {
        result.textContent = 'Testing…';
        const r = await attempt(() => api.post('/api/settings/llm/test', values()));
        result.textContent = r ? r.message : '';
        result.className = r && r.ok ? 'ok-text' : 'bad-text';
      }),
      button('Save', null, { kind: 'primary', type: 'submit' }),
      llm.key_source === 'stored' ? button('Remove the key', async () => { await attempt(() => api.put('/api/settings/llm', { api_key: null }), 'Key removed.'); render(ctx); }, { kind: 'quiet' }) : null),
    result);
  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    const saved = await attempt(() => api.put('/api/settings/llm', values()), 'Saved.');
    if (saved) { key.value = ''; await ctx.refreshInstance(); render(ctx); }
  });
  return panel('Language model', form);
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
