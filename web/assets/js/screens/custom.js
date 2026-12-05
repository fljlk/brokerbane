import { api, onEvent } from '../api.js';
import { day, debounce, h, replace } from '../dom.js';
import { attempt, button, chip, confirmDialog, empty, failed, field, input, link, loading, measured, pageHead, panel } from '../ui.js';

const STATUS = {
  finding_contact: ['Looking for their privacy contact', 'cool'],
  contact_found: ['Contact found: confirm it', 'person'],
  needs_you: ['Needs you: no contact found', 'person'],
  filed: ['Letter written', 'ok'],
  form_ready: ['Form ready to fill in', 'person'],
  submitted: ['Form submitted', 'ok'],
};

export async function render(ctx) {
  const { root, base, personId } = ctx;
  const url = input({ type: 'url', name: 'url', placeholder: 'https://site.example/your-name', required: true, autocomplete: 'off', inputmode: 'url' });
  const note = input({ name: 'note', placeholder: 'Optional: what it shows', autocomplete: 'off' });
  const form = h('form', { class: 'submit-row' }, field('Address of a page that shows your data', url), field('Note', note), button('Find their contact', null, { kind: 'primary', type: 'submit' }));
  const list = h('div');
  replace(root, pageHead('Custom removals', 'A site that is on no registry? Give the page that shows you. brokerbane reads only that site\'s own pages for a privacy contact, shows you what it found, and writes nothing until you confirm.'),
    panel(null, form, { lead: true }), list);
  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    const created = await attempt(() => api.post(`${base}/custom`, { url: url.value, note: note.value }), 'Looking for their privacy contact.');
    if (created) { url.value = ''; note.value = ''; load(); }
  });

  async function load() {
    replace(list, loading(3));
    let rows;
    try { rows = await api.get(`${base}/custom`); } catch (error) { replace(list, failed(error, load)); return; }
    if (!rows.length) { replace(list, empty('No custom removals yet. Paste the address of a page that lists you, above.')); return; }
    replace(list, h('ul', { class: 'letters' }, rows.map((row) => card(ctx, row, load))));
  }
  await load();
  const later = debounce(load, 300);
  return onEvent((event) => { if (event.person_id === personId && ['custom', 'state'].includes(event.type)) later(); });
}

function card(ctx, row, load) {
  const [label, tone] = STATUS[row.status] || [row.status, 'neutral'];
  const found = row.found || {};
  const email = input({ type: 'email', value: row.contact_email || '', 'aria-label': 'Privacy email address', autocomplete: 'off' });
  const actions = [];
  if (['contact_found', 'needs_you'].includes(row.status)) {
    actions.push(h('form', { class: 'submit-row submit-row--tight', onsubmit: async (event) => {
      event.preventDefault();
      const done = await attempt(() => api.post(`${ctx.base}/custom/${row.id}/confirm`, { email: email.value }), 'Letter written. It waits in the outbox.');
      if (done) load();
    } }, field('Write to', email), button('Confirm and write the letter', null, { kind: 'primary', type: 'submit' })));
    if (row.contact_form) {
      actions.push(button('Use their form instead', () => attempt(() => api.post(`${ctx.base}/custom/${row.id}/confirm`, { form_url: row.contact_form }), 'Form sheet ready in the outbox.').then(load)));
    }
    actions.push(button('Look again', () => attempt(() => api.post(`${ctx.base}/custom/${row.id}/search`)).then(load), { kind: 'quiet' }));
  }
  if (row.status === 'filed' && row.ref) actions.push(link('Open the request', `#/p/${ctx.personId}/removals/${encodeURIComponent(row.ref)}`, { kind: 'secondary' }));
  if (row.status === 'form_ready') actions.push(link('Fill it in from the outbox', `#/p/${ctx.personId}/outbox`, { kind: 'secondary' }));
  actions.push(button('Remove', async () => {
    if (await confirmDialog({ title: `Remove ${row.site}?`, body: h('p', null, 'This forgets the custom removal. A letter already written stays in the outbox.'), confirm: 'Remove', kind: 'secondary' })) {
      await attempt(() => api.del(`${ctx.base}/custom/${row.id}`)); load();
    }
  }, { kind: 'quiet', small: true }));

  return h('li', { class: 'letter-card' },
    h('div', { class: 'letter-card__head' }, h('h3', null, row.site), chip(label, tone), measured(day(row.created_at))),
    h('p', { class: 'muted' }, h('a', { href: row.url, class: 'link', target: '_blank', rel: 'noopener noreferrer' }, row.url), row.note ? ` (${row.note})` : ''),
    found.emails?.length ? h('p', null, 'Found ', measured(found.emails[0].address), ' on ', h('a', { href: found.emails[0].source, class: 'link', target: '_blank', rel: 'noopener noreferrer' }, found.emails[0].source)) : null,
    found.forms?.length ? h('p', null, 'Opt-out form: ', h('a', { href: found.forms[0].url, class: 'link', target: '_blank', rel: 'noopener noreferrer' }, found.forms[0].url)) : null,
    row.error ? h('p', { class: 'muted' }, 'Could not read the site: ' + row.error) : null,
    found.pages_read?.length ? h('p', { class: 'muted' }, `Read ${found.pages_read.length} of its pages.`) : null,
    h('div', { class: 'row' }, actions));
}
