// The Sending limits section of Settings: how many letters a day and a week this mailbox may send, with the provider's default,
// the ceiling the person may raise it to, and the warm-up and back-off that halve it for a while.
import { api } from '../api.js';
import { day, h, replace } from '../dom.js';
import { attempt, button, confirmDialog, empty, field, input, panel, region } from '../ui.js';

export function limitsPanel(ctx) {
  const body = h('div', { class: 'stack' });
  const load = () => region(body, () => api.get(`${ctx.base}/pace`), (pace) => view(ctx, pace, load), { rows: 3 });
  load();
  return panel('Sending limits', body);
}

function view(ctx, pace, reload) {
  if (!pace.mailbox) return empty('Save your details above first. The limits belong to the address letters are sent from.');
  const ceiling = pace.ceiling;
  const dayBox = input({ type: 'number', min: 1, max: ceiling.day, inputmode: 'numeric', value: pace.chosen.day, name: 'cap-day' });
  const weekBox = input({ type: 'number', min: 1, max: ceiling.week, inputmode: 'numeric', value: pace.chosen.week, name: 'cap-week' });
  const problem = h('p', { class: 'field__error', role: 'alert' });
  const form = h('form', { class: 'stack-s' },
    h('p', null, `Every letter goes to a new address with near-identical text, which is what ${pace.provider_name}'s spam filters look for, so brokerbane starts well below what the provider allows. `,
      'The same caps apply to letters you send by hand and mark as sent.'),
    h('dl', { class: 'facts' },
      h('dt', null, 'Default'), h('dd', { class: 'measured' }, `${pace.default.day} a day, ${pace.default.week} a week`),
      h('dt', null, 'In force now'), h('dd', null, h('span', { class: 'measured' }, `${pace.cap_day} a day, ${pace.cap_week} a week`),
        pace.warmup ? ` (halved while the mailbox warms up${pace.warmup_ends_at ? `, until ${day(pace.warmup_ends_at)}` : ', for 14 days after the first letter'})` : '',
        pace.reduced ? ` (halved after a refusal, until ${day(pace.reduced_until)})` : ''),
      h('dt', null, 'Ceiling'), h('dd', { class: 'measured' }, `${ceiling.day} a day, ${ceiling.week} a week`)),
    h('div', { class: 'grid-fields' },
      field('Letters a day', dayBox, `Lower is always fine. You can raise it to ${ceiling.day}, after a warning.`),
      field('Letters a week', weekBox, `Up to ${ceiling.week}.`)),
    problem,
    h('div', { class: 'row' },
      button('Save the limits', null, { kind: 'primary', type: 'submit' }),
      pace.own.day || pace.own.week ? button('Back to the defaults', async () => {
        if (await attempt(() => api.put(`${ctx.base}/pace/limits`, { reset: true }), 'Back to the defaults.')) reload();
      }, { kind: 'quiet' }) : null));
  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    problem.textContent = '';
    const values = { day: Number(dayBox.value), week: Number(weekBox.value) };
    if (values.day > ceiling.day || values.week > ceiling.week) {
      problem.textContent = `${values.day > ceiling.day ? `${values.day} a day` : `${values.week} a week`} is past the ceiling: ${ceiling.day} a day and ${ceiling.week} a week. Past that, mailboxes get blocked.`;
      return;
    }
    const raising = values.day > pace.default.day || values.week > pace.default.week;
    if (raising && !await confirmDialog({ title: `Raise the limits for ${pace.provider_name}?`, confirm: 'Raise them', kind: 'secondary',
      body: h('p', null, `${pace.provider_name} may block your mailbox if it sends many near-identical letters to new addresses, even below its published limits. A blocked mailbox stops all your mail until the provider lifts it.`) })) return;
    try {
      await api.put(`${ctx.base}/pace/limits`, { ...values, confirm: raising });
      await attempt(async () => true, 'Saved.');
      reload();
    } catch (error) { problem.textContent = error.message; }
  });
  return form;
}
