import { api, onEvent } from '../api.js';
import { day, debounce, h, moment, replace } from '../dom.js';
import { attempt, bucketChip, button, checkbox, chip, copyButton, dl, empty, failed, field, input, link, loading, measured, pageHead, panel, select, table, textarea } from '../ui.js';

export async function render(ctx) {
  return ctx.params[0] ? detail(ctx, ctx.params[0]) : list(ctx);
}

async function list(ctx) {
  const { root, base, query, personId, store } = ctx;
  const bucket = select([['', 'Every status'], ...store.instance.buckets.map((b) => [b.key, b.label])], query.get('bucket') || '', { 'aria-label': 'Status' });
  const overdue = checkbox('Past the deadline only', query.get('overdue') === '1');
  const search = input({ type: 'search', placeholder: 'Broker or reference', value: query.get('q') || '', 'aria-label': 'Search requests', autocomplete: 'off' });
  const results = h('div');
  replace(root, pageHead('Removals', 'Every request brokerbane made for you: who, when, and what they said.',
    link('Write the next letters', `#/p/${personId}/outbox`, { kind: 'secondary' })),
  h('div', { class: 'filters' }, bucket, overdue.el, search), results);

  const load = async () => {
    ctx.setQuery({ bucket: bucket.value, overdue: overdue.box.checked ? '1' : '', q: search.value.trim() });
    replace(results, loading(6));
    let data;
    try {
      const params = new URLSearchParams({ bucket: bucket.value, overdue: overdue.box.checked ? 'true' : 'false', q: search.value.trim() });
      data = await api.get(`${base}/requests?${params}`);
    } catch (error) { replace(results, failed(error, load)); return; }
    if (!data.rows.length) {
      const filtered = bucket.value || overdue.box.checked || search.value.trim();
      replace(results, filtered ? empty('No request matches these filters.', button('Clear the filters', () => { bucket.value = ''; overdue.box.checked = false; search.value = ''; load(); }))
        : empty('No requests yet. Letters you write appear here once they exist.', link('Go to the outbox', `#/p/${personId}/outbox`, { kind: 'primary' })));
      return;
    }
    replace(results, h('p', { class: 'count' }, `${data.total} requests`), table([
      { label: 'Broker', cell: (r) => h('a', { href: `#/p/${personId}/removals/${encodeURIComponent(r.ref)}`, class: 'link' }, r.broker) },
      { label: 'Status', cell: (r) => bucketChip(r.bucket, r.bucket_label) },
      { label: 'What they say', class: 'muted', cell: (r) => r.state_words },
      { label: 'Sent', class: 'num', cell: (r) => measured(r.sent_at ? day(r.sent_at) : 'not yet') },
      { label: 'Deadline', class: 'num', cell: (r) => r.due_at ? measured(day(r.due_at), r.overdue ? 'measured--bad' : '') : '' },
      { label: 'Asked again', class: 'num', cell: (r) => r.next_request_at ? measured(day(r.next_request_at), 'measured--cool') : '' },
      { label: 'Reference', class: 'num', cell: (r) => measured(r.ref) },
    ], data.rows, { caption: 'Removal requests', onRow: (r) => ctx.navigate(`p/${personId}/removals/${encodeURIComponent(r.ref)}`) }));
  };
  const later = debounce(load, 300);
  bucket.addEventListener('change', load);
  overdue.box.addEventListener('change', load);
  search.addEventListener('input', later);
  await load();
  return onEvent((event) => { if (event.person_id === personId && event.type === 'state') later(); });
}

const WHO = { created: 'machine', sent: 'person', reminded: 'machine', answered: 'machine', removed: 'machine' };
function trailEntry(event) {
  let who = WHO[event.kind] || 'machine';
  let what;
  if (event.kind === 'created') what = event.to_state === 'form' ? 'Form sheet written' : 'Letter written';
  else if (event.kind === 'sent') what = 'Sent in your name';
  else if (event.kind === 'reminded') what = 'Reminder written';
  else if (event.kind === 'answered') what = 'Answer written: ' + (event.detail || []).join(', ').replaceAll('_', ' ');
  else if (event.kind === 'removed') what = 'Letter discarded before it was sent';
  else {
    who = ['done', 'no_record', 'acknowledged', 'refused', 'bounced', 'form'].includes(event.to_state) ? 'broker' : 'machine';
    what = (who === 'broker' ? 'Broker: ' : 'Now: ') + (STATE_WORDS[event.to_state] || event.to_state);
  }
  return h('li', { class: ['trail__item', `trail__item--${who}`] },
    h('span', { class: 'trail__time measured' }, moment(event.at)),
    h('span', { class: 'trail__who' }, who === 'person' ? 'You' : who === 'broker' ? 'Broker' : 'brokerbane'),
    h('span', { class: 'trail__what' }, what),
    event.seen_late ? chip('seen later', 'neutral') : null);
}

const STATE_WORDS = {
  id_wall: 'their only form demands ID', form: 'they want their form filled in', draft: 'letter written, not sent', sent: 'sent, waiting',
  acknowledged: 'they said "received"', answered: 'you answered their excuse', refused: 'refused twice', bounced: 'their address is dead',
  done: 'they say deleted', no_record: 'they hold nothing', not_applicable: 'only holds people elsewhere',
};

// A broker's reply as it arrived. The mail runs in a sandboxed frame: no script, nothing fetched from the internet,
// links open in a new tab. Its links are also listed, since a broker often wants one clicked (a form, a confirmation).
function repliesPanel(base, ref, mails) {
  const view = h('div', { class: 'stack-s', 'aria-live': 'polite' });
  const open = async (mail, trigger) => {
    replace(view, loading(4));
    let m;
    try { m = await api.get(`${base}/requests/${encodeURIComponent(ref)}/mails/${encodeURIComponent(mail.id)}`); } catch (error) { replace(view, failed(error, () => open(mail, trigger))); return; }
    const frame = h('iframe', { class: 'mail-frame', title: `Reply from ${m.from}`, sandbox: 'allow-popups allow-popups-to-escape-sandbox', referrerpolicy: 'no-referrer' });
    frame.srcdoc = m.page;
    replace(view,
      dl([['From', m.from], ['Subject', m.subject], m.date ? ['Received', measured(moment(m.date))] : null]),
      m.links.length ? h('details', { class: 'mail-links', open: m.links.length <= 6 },
        h('summary', null, `Links in this mail (${m.links.length})`),
        h('ul', { class: 'plain-list' }, m.links.map((url) => h('li', null, link(url, url, { external: true }))))) : null,
      frame);
  };
  const list = h('ul', { class: 'plain-list' }, mails.map((mail) => h('li', { class: 'letter-actions' },
    h('span', null, mail.date ? measured(day(mail.date)) : '', ' ', mail.from), h('span', { class: 'muted' }, mail.subject),
    button('Read it', (event) => open(mail, event.currentTarget), { kind: 'secondary', small: true }))));
  if (mails.length === 1) open(mails[0]);
  return panel(mails.length === 1 ? 'Their reply' : `Their replies (${mails.length})`, h('div', { class: 'stack-s' }, mails.length > 1 ? list : null, view),
    { lead: true });
}

async function detail(ctx, ref) {
  const { root, base, personId } = ctx;
  const body = h('div', { class: 'stack' });
  replace(root, h('p', { class: 'crumb' }, link('Removals', `#/p/${personId}/removals`)), body);
  const load = async () => {
    replace(body, loading(6));
    let r;
    try { r = await api.get(`${base}/requests/${encodeURIComponent(ref)}`); } catch (error) { replace(body, failed(error, load)); return; }
    document.title = `${r.broker} | brokerbane`;
    const reply = textarea({ name: 'reply', placeholder: 'Paste their whole reply, subject line included.', rows: 8 });
    const outcome = h('div', { 'aria-live': 'polite' });
    const replyForm = h('form', { class: 'stack-s' }, field('What did they write back?', reply, 'brokerbane reads it, tells you what it means and writes your answer. It never opens their links.'),
      button('Read their reply', null, { kind: 'primary', type: 'submit' }), outcome);
    replyForm.addEventListener('submit', async (event) => {
      event.preventDefault();
      if (!reply.value.trim()) { reply.focus(); return; }
      const result = await attempt(() => api.post(`${base}/requests/${encodeURIComponent(ref)}/reply`, { text: reply.value }));
      if (result) {
        replace(outcome, h('div', { class: 'callout' }, h('p', null, h('strong', null, (result.kind || '').replace('_', ' ') + ': '), result.meaning),
          result.answer ? h('p', null, 'Your answer is written and waits in the outbox.') : null));
        reply.value = '';
        setTimeout(load, 1200);
      }
    });
    replace(body,
      h('header', { class: 'page-head' }, h('div', null, h('h1', null, r.broker), h('p', { class: 'lead' }, bucketChip(r.bucket, r.bucket_label), ' ', r.state_words)),
        r.bucket === 'needs_you' && r.form_url ? link('Open their form', r.form_url, { external: true, kind: 'primary' }) : null),
      h('div', { class: 'grid-2 grid-2--wide' },
        panel('Trail', r.trail.length ? h('ol', { class: 'trail trail--spine' }, r.trail.filter((e) => !(e.kind === 'state' && e.to_state === 'sent')).map(trailEntry)) : empty('Nothing recorded yet.')),
        panel('Facts', dl([
          ['Reference', measured(r.ref)], ['Writes to', r.to ? measured(r.to) : 'their form'], ['Law', r.law_name || r.law || ''],
          ['Sent', r.sent_at ? measured(day(r.sent_at)) : 'not yet'], ['Deadline', r.due_at ? measured(day(r.due_at), r.overdue ? 'measured--bad' : '') : ''],
          r.next_request_at ? ['Asked again', measured(day(r.next_request_at), 'measured--cool')] : null,
        ]))),
      r.mails && r.mails.length ? repliesPanel(base, ref, r.mails) : null,
      r.sent_at ? panel(r.mails && r.mails.length ? 'Another reply came in' : 'A reply came in', replyForm, { lead: !(r.mails && r.mails.length) }) : null,
      r.waiting.length ? panel('Waiting to be sent', h('div', { class: 'stack-s' }, r.waiting.map((item) => h('div', { class: 'letter-actions' },
        h('span', null, item.kind), link('Open in my mail app', item.mailto, { kind: 'secondary' }), copyButton('Copy letter', item.body)))),
      { actions: link('Outbox', `#/p/${personId}/outbox`) }) : null,
      r.bucket === 'needs_you' && r.state === 'form' ? panel('Their form demands an ID?', h('div', { class: 'stack-s' },
        h('p', null, 'Never send one. Tell brokerbane and the request carries on in writing, or it shows you where to complain.'),
        button('Their form demands ID', () => attempt(() => api.post(`${base}/requests/${encodeURIComponent(ref)}/id-wall`), 'Recorded. The request carries on without an ID.').then(load)))) : null,
      panel('The letter', h('div', { class: 'stack-s' }, h('p', null, h('strong', null, r.subject || '')), h('pre', { class: 'letter' }, r.body || '')),
        { actions: copyButton('Copy', r.body || '') }),
      r.log.length ? panel('Notes from the record', h('ul', { class: 'plain-list measured-list' }, r.log.map((line) => h('li', null, line)))) : null);
  };
  await load();
  return null;
}
