import { api, onEvent } from '../api.js';
import { day, debounce, h, moment, plural, relative, replace } from '../dom.js';
import { attempt, button, chip, empty, link, loading, failed, pageHead, panel, table } from '../ui.js';
import { mailboxAlerts, paceBlock } from './pace.js';

const MEANING = {
  not_started: 'No letter has gone to them yet.',
  in_progress: 'Asked; the legal clock is running.',
  needs_you: 'A form, an ID wall, a refusal or a dead address.',
  monitoring: 'They say deleted; asked again on a cycle.',
  completed: 'They hold nothing on you, say deleted with the cycle off, or hold only people elsewhere.',
};

export async function render(ctx) {
  const { root, person, base } = ctx;
  const body = h('div', { class: 'stack' });
  replace(root, pageHead('Overview', `Where every broker stands for ${person.display_name}. A sent letter is not a deletion.`), body);

  const load = async () => {
    replace(body, loading(5));
    let data;
    try { data = await api.get(`${base}/overview`); } catch (error) { replace(body, failed(error, load)); return; }
    replace(body, ...view(ctx, data, load));
  };
  await load();
  const reload = debounce(() => load(), 400);
  return onEvent((event) => {
    if (event.type === 'reconnected' || (event.person_id === ctx.personId && ['state', 'task_run', 'approval', 'custom'].includes(event.type))) reload();
  });
}

function view(ctx, data, load) {
  const { personId, store } = ctx;
  const parts = [];
  if (!data.profile) {
    parts.push(panel('Tell brokerbane who you are', h('div', { class: 'stack-s' },
      h('p', null, 'Letters go out in your name, so they need your full legal name, an email address and where you live. Nothing else: never a street address, a birthday or an ID.'),
      h('div', { class: 'row' }, link('Fill in the form', `#/p/${personId}/settings/profile`, { kind: 'primary' }), link('Ask the agent instead', `#/p/${personId}/agent`, { kind: 'secondary' }))),
    { lead: true }));
    return parts;
  }

  // the ledger: the screen's one object
  const labels = Object.fromEntries(store.instance.buckets.map((b) => [b.key, b.label]));
  const cells = store.instance.buckets.map((b) => h('a', { class: ['reading', `reading--${b.key}`], href: `#/p/${personId}/removals?bucket=${b.key}` },
    h('span', { class: 'reading__label' }, labels[b.key]),
    h('span', { class: 'reading__value' }, String(data.buckets[b.key] ?? 0)),
    h('span', { class: 'reading__note' }, MEANING[b.key])));
  parts.push(h('section', { class: 'ledger', 'aria-label': 'Brokers by status' }, cells));
  if (data.outside_region) {
    parts.push(h('p', { class: 'muted' }, `${plural(data.outside_region, 'broker holds', 'brokers hold')} only people from elsewhere, so ${data.outside_region === 1 ? 'it is' : 'they are'} not written to or chased. `,
      link('See them on the Brokers screen', `#/p/${personId}/brokers?region=outside`)));
  }

  const status = data.status;
  const alerts = data.pace.alerts;
  const waiting = [
    ...mailboxAlerts(alerts),
    data.pending_approvals ? h('li', null, h('a', { href: `#/p/${personId}/agent`, class: 'link link--person' }, plural(data.pending_approvals, 'action waits', 'actions wait') + ' for your approval')) : null,
    status.letters_waiting ? h('li', null, h('a', { href: `#/p/${personId}/outbox`, class: 'link link--person' }, plural(status.letters_waiting, 'letter') + ' written, not sent')) : null,
    status.forms_waiting ? h('li', null, h('a', { href: `#/p/${personId}/outbox`, class: 'link link--person' }, plural(status.forms_waiting, 'form') + ' to fill in')) : null,
    status.overdue ? h('li', null, h('a', { href: `#/p/${personId}/removals?overdue=1`, class: 'link link--person' }, plural(status.overdue, 'broker') + ' past the legal deadline')) : null,
  ].filter(Boolean);
  parts.push(h('div', { class: 'grid-2' },
    panel('Waiting on you', waiting.length ? h('ul', { class: 'todo' }, waiting)
      : empty('Nothing waits on you. The next batch of letters is one click away.',
        button('Write the next letters', () => attempt(() => api.post(`${ctx.base}/write-letters`, { limit: 20 }), (r) => `${plural(r.written, 'letter')} written. They are in the outbox.`).then(load), { kind: 'primary' }))),
    panel('Figures', h('dl', { class: 'facts' },
      h('dt', null, 'Brokers known'), h('dd', { class: 'measured' }, String(status.brokers_known)),
      h('dt', null, 'Letters sent'), h('dd', { class: 'measured' }, String(status.sent_total)),
      h('dt', null, 'Past the deadline'), h('dd', { class: 'measured' }, String(status.overdue)),
      h('dt', null, 'Next re-request'), h('dd', { class: 'measured measured--cool' }, status.next_request_at ? `${day(status.next_request_at)} (${relative(status.next_request_at)})` : 'none yet')))));

  parts.push(panel('Sending pace', paceBlock(data.pace), { actions: link('Open the Outbox', `#/p/${personId}/outbox`) }));

  if (data.routine_offer) {
    parts.push(panel('Keep it going without you', h('div', { class: 'stack-s' },
      h('p', null, 'Run the routine every Monday at 09:00: refresh the broker list, write the next 20 letters and the reminders. It sends nothing; you still choose when letters go.'),
      h('div', { class: 'row' },
        button('Schedule the weekly routine', () => attempt(() => api.post(`${ctx.base}/routine-offer`, { accept: true }), 'Weekly routine scheduled.').then(load), { kind: 'secondary' }),
        button('Not now', () => attempt(() => api.post(`${ctx.base}/routine-offer`, { accept: false })).then(load), { kind: 'quiet' })))));
  }

  // what the machine did and will do: cool
  const trail = data.latest_runs.length ? h('ol', { class: 'trail' }, data.latest_runs.map((run) => h('li', { class: 'trail__item trail__item--machine' },
    h('span', { class: 'trail__time measured measured--cool' }, moment(run.started_at)),
    h('span', { class: 'trail__who' }, run.kind.replace('_', ' ')),
    h('span', { class: 'trail__what' }, run.summary || run.status),
    run.status !== 'succeeded' ? chip(run.status.replace('_', ' '), run.status === 'failed' ? 'bad' : ['waiting_approval', 'waiting_unlock'].includes(run.status) ? 'person' : 'cool') : null)))
    : empty('Nothing has run yet.', link('Open tasks', `#/p/${personId}/tasks`, { kind: 'secondary' }));
  parts.push(panel('The machine', h('div', { class: 'stack-s' },
    data.next_task ? h('p', null, 'Next: ', h('strong', null, data.next_task.name), ' ', h('span', { class: 'measured measured--cool' }, `${moment(data.next_task.next_run_at)} (${relative(data.next_task.next_run_at)})`)) : h('p', null, 'No task is scheduled.'),
    trail), { actions: link('All tasks', `#/p/${personId}/tasks`) }));

  if (data.household) {
    const keys = store.instance.buckets.map((b) => b.key);
    parts.push(panel('Household', table(
      [{ label: 'Person', cell: (r) => h('a', { href: `#/p/${r.id}/overview`, class: 'link' }, r.display_name) },
        ...keys.map((k) => ({ label: labels[k], class: 'num', cell: (r) => r.counts[k] }))],
      [...data.household.people, { id: personId, display_name: 'Everyone', counts: data.household.total }], { caption: 'Household by status' })));
  }

  if (data.more_steps?.length) {
    parts.push(panel('Free steps beyond brokers', h('ul', { class: 'plain-list' }, data.more_steps.map((text) => h('li', null, text)))));
  }
  return parts;
}
