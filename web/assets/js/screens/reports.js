import { api } from '../api.js';
import { day, h, replace } from '../dom.js';
import { attempt, button, chip, empty, failed, link, loading, measured, pageHead, panel, table } from '../ui.js';

function monthName(period) {
  const [year, month] = period.split('-').map(Number);
  return new Date(Date.UTC(year, month - 1, 1)).toLocaleString('en-GB', { month: 'long', year: 'numeric', timeZone: 'UTC' });
}

export async function render(ctx) {
  return ctx.params[0] ? one(ctx, ctx.params[0]) : list(ctx);
}

async function list(ctx) {
  const { root, base, personId } = ctx;
  const body = h('div');
  replace(root, pageHead('Reports', 'Once a month: what was done for you, and what still needs you. Kept exactly as it was made.',
    button('Make last month\'s report', async () => { const r = await attempt(() => api.post(`${base}/reports/build`)); if (r) ctx.navigate(`p/${personId}/reports/${r.period}`); })), body);
  replace(body, loading(3));
  try {
    const rows = await api.get(`${base}/reports`);
    replace(body, rows.length ? table([
      { label: 'Month', cell: (r) => h('a', { class: 'link', href: `#/p/${personId}/reports/${r.period}` }, monthName(r.period)) },
      { label: 'Summary', cell: (r) => r.data.summary },
      { label: 'Made', class: 'num', cell: (r) => measured(day(r.created_at)) },
      { label: 'Email', cell: (r) => r.emailed_at ? chip('sent to you', 'ok') : h('span', { class: 'muted' }, 'not sent') },
    ], rows, { caption: 'Monthly reports', onRow: (r) => ctx.navigate(`p/${personId}/reports/${r.period}`) })
      : empty('No reports yet. The first one is made on the 1st of next month, or now.', button('Make last month\'s report', async () => { const r = await attempt(() => api.post(`${base}/reports/build`)); if (r) ctx.navigate(`p/${personId}/reports/${r.period}`); }, { kind: 'primary' })));
  } catch (error) { replace(body, failed(error, () => list(ctx))); }
}

async function one(ctx, period) {
  const { root, base, personId } = ctx;
  replace(root, loading(5));
  let report;
  try { report = await api.get(`${base}/reports/${period}`); } catch (error) { replace(root, h('p', { class: 'crumb' }, link('Reports', `#/p/${personId}/reports`)), failed(error)); return; }
  const d = report.data;
  replace(root, h('p', { class: 'crumb' }, link('Reports', `#/p/${personId}/reports`)),
    h('header', { class: 'page-head' }, h('div', null, h('h1', null, monthName(period)), h('p', { class: 'lead' }, d.summary))),
    h('section', { class: 'ledger ledger--small', 'aria-label': 'Brokers by status at the time' }, d.buckets.map((b) => h('div', { class: 'reading' },
      h('span', { class: 'reading__label' }, b.label), h('span', { class: 'reading__value' }, String(b.count))))),
    h('div', { class: 'grid-2' },
      panel('That month', h('dl', { class: 'facts' },
        h('dt', null, 'Letters sent'), h('dd', { class: 'measured' }, String(d.sent)),
        d.replies.map((r) => [h('dt', null, 'Brokers that ' + r.words.replace(/^they /, '')), h('dd', { class: 'measured' }, String(r.count))]),
        h('dt', null, 'Moved to monitoring'), h('dd', { class: 'measured' }, String(d.to_monitoring)))),
      panel('Still needs you', h('dl', { class: 'facts' },
        h('dt', null, 'Brokers that need you'), h('dd', { class: 'measured' }, String(d.needs_you)),
        h('dt', null, 'Complaints ready to file'), h('dd', { class: 'measured' }, String(d.complaints_ready)),
        h('dt', null, 'Letters waiting'), h('dd', { class: 'measured' }, String(d.letters_waiting))))),
    h('p', { class: 'muted' }, `Made ${day(report.created_at)}. A broker saying it deleted your data is a claim, not proof.`));
}
