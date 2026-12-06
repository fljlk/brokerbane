// How fast letters may go out from a mailbox: the count against the caps, any pause, the next time, the expected finish and the
// batch that is going out. Shown at the top of the Outbox and on the Overview, and the Needs-you items about the mailbox itself.
import { day, h, moment, plural, relative } from '../dom.js';
import { button, chip, confirmDialog, link } from '../ui.js';

function meter(value, max, label) {
  return h('progress', { class: 'meter', value: Math.min(value, max), max: Math.max(max, 1), 'aria-label': label });
}

function weeks(stamp) {
  const days = Math.max(0, Math.round((stamp * 1000 - Date.now()) / 86400000));
  if (days < 14) return days <= 1 ? 'within a day' : `in about ${days} days`;
  return `in about ${Math.round(days / 7)} weeks`;
}

// The Needs-you items about the mailbox: the provider pushed back, or Microsoft wants a fresh sign-in.
export function mailboxAlerts(alerts) {
  return (alerts || []).map((item) => h('li', { class: 'callout callout--person', role: 'alert' },
    h('strong', null, item.title),
    h('p', null, item.body, item.until ? ` Paused until ${moment(item.until)} (${relative(item.until)}).` : ''),
    item.link ? link(item.link.label, item.link.url, { external: item.link.url.startsWith('http'), kind: 'secondary', small: true }) : null));
}

// `onStop` is given when the person may stop the batch from here (the Outbox); `onChange` reloads the screen.
export function paceBlock(pace, { onStop } = {}) {
  const job = pace.job;
  const going = job && job.state === 'running';
  const facts = [
    h('dt', null, 'Today'),
    h('dd', null, h('span', { class: 'measured' }, `${pace.sent_day} of ${pace.cap_day}`), meter(pace.sent_day, pace.cap_day, `Letters sent in the last 24 hours, of ${pace.cap_day}`)),
    h('dt', null, 'This week'),
    h('dd', null, h('span', { class: 'measured' }, `${pace.sent_week} of ${pace.cap_week}`), meter(pace.sent_week, pace.cap_week, `Letters sent in the last 7 days, of ${pace.cap_week}`)),
  ];
  let next;
  if (pace.sign_in_again) next = 'Paused until you sign in to Microsoft again.';
  else if (pace.paused) next = `Paused until ${moment(pace.paused_until)} (${relative(pace.paused_until)}).`;
  else if (pace.blocked && pace.blocked.until && pace.blocked.reason !== 'gap') next = `The next automatic letter may go ${moment(pace.blocked.until)} (${relative(pace.blocked.until)}).`;
  else if (pace.next_send_at) next = `The next automatic letter goes at ${moment(pace.next_send_at)}.`;
  else next = pace.by_hand ? 'This mailbox is used by hand: each letter is yours to send.' : 'Ready: nothing holds the next letter back.';
  facts.push(h('dt', null, 'Next letter'), h('dd', null, next));
  if (pace.waiting) {
    facts.push(h('dt', null, 'Waiting'), h('dd', null, plural(pace.waiting, 'letter'),
      pace.finish_at ? [' ', h('span', { class: 'muted' }, `At this pace they will all have gone ${weeks(pace.finish_at)} (${day(pace.finish_at)}).`)] : null));
  }
  const notes = [];
  if (pace.warmup) notes.push(chip('Warming up: half the usual caps', 'cool'), pace.warmup_ends_at ? h('span', { class: 'muted small' }, ` until ${day(pace.warmup_ends_at)}`) : h('span', { class: 'muted small' }, ' for 14 days after the first letter'));
  if (pace.reduced) notes.push(' ', chip('Caps halved after a refusal', 'person'), h('span', { class: 'muted small' }, ` until ${day(pace.reduced_until)}`));
  return h('div', { class: 'stack-s pace' },
    h('dl', { class: 'facts' }, facts),
    notes.length ? h('p', { class: 'row row--tight' }, notes) : null,
    going ? h('div', { class: 'stack-s pace__job' },
      h('p', null, h('strong', null, `Sending: ${job.sent} of ${job.total} sent`), job.left ? `, ${job.left} to go, one at a time.` : '.'),
      meter(job.sent, job.total, `Letters of this batch sent: ${job.sent} of ${job.total}`),
      job.message ? h('p', { class: 'muted' }, job.message) : null,
      onStop ? h('div', { class: 'row' }, button('Stop sending', onStop, { kind: 'secondary', small: true })) : null) : null,
    job && job.state === 'stopped' && job.message ? h('p', { class: 'callout', role: 'status' }, job.message) : null,
    h('p', { class: 'muted small' }, 'Every letter goes to a new address with near-identical text, so providers watch for bursts. Letters go out 3 to 9 minutes apart, and the ones you send by hand count too.'));
}

// A letter the person is about to open or mark sent past a cap: name the provider and let them go on only if they confirm.
export function wouldPass(pace, extra = 1) {
  return pace.sent_day + extra > pace.cap_day || pace.sent_week + extra > pace.cap_week;
}

export async function confirmOverCap(pace, extra = 1) {
  if (!wouldPass(pace, extra)) return true;
  const today = pace.sent_day + extra > pace.cap_day;
  return confirmDialog({
    title: `${pace.provider_name} may block your mailbox`,
    confirm: 'Go on anyway', kind: 'secondary',
    body: h('div', { class: 'stack-s' },
      h('p', null, `${pace.provider_name} may block your mailbox if you send more ${today ? 'today' : 'this week'}. You have sent ${today ? pace.sent_day : pace.sent_week} from it ${today ? 'in the last 24 hours' : 'in the last 7 days'}, and the cap is ${today ? pace.cap_day : pace.cap_week}.`),
      h('p', { class: 'muted' }, 'Every letter goes to a new address with near-identical text, which is what spam filters look for. Going on is your choice; the letter is counted either way.')),
  });
}
