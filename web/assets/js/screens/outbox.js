import { api, onEvent } from '../api.js';
import { debounce, h, plural, replace } from '../dom.js';
import { attempt, button, confirmDialog, copyButton, empty, failed, link, loading, measured, pageHead, panel, select } from '../ui.js';
import { confirmOverCap, mailboxAlerts, paceBlock } from './pace.js';

export async function render(ctx) {
  const { root, base, personId } = ctx;
  const body = h('div', { class: 'stack' });
  const limit = select([['10', '10 letters'], ['20', '20 letters'], ['50', '50 letters']], '20', { 'aria-label': 'How many letters' });
  const write = button('Write the next letters', async () => {
    const result = await attempt(() => api.post(`${base}/write-letters`, { limit: Number(limit.value) }), (r) => r.written ? `${plural(r.written, 'letter')} written.` : 'Every broker on the list has a letter already.');
    if (result) load();
  });
  replace(root, pageHead('Outbox', 'Letters wait here until they go out from your own mailbox. Each one gives the broker your name, email and city, nothing more.',
    h('div', { class: 'row' }, limit, write)), body);

  async function load() {
    replace(body, loading(4));
    let data;
    try { data = await api.get(`${base}/outbox`); } catch (error) { replace(body, failed(error, load)); return; }
    const parts = [];
    const pace = data.pace;
    const stop = () => attempt(() => api.post(`${base}/outbox/send/cancel`), 'Stopped. The letters not yet sent are still here.').then(load);
    parts.push(panel('Sending pace', h('div', { class: 'stack-s' }, pace.alerts.length ? h('ul', { class: 'alerts' }, mailboxAlerts(pace.alerts)) : null, paceBlock(pace, { onStop: stop }))));
    if (data.letters.length) {
      const sendAll = data.can_send
        ? button(`Send ${plural(data.letters.length, 'letter')} from my mailbox`, async () => {
          const yes = await confirmDialog({ title: 'Send from your mailbox?', confirm: 'Send them',
            body: h('div', { class: 'stack-s' }, h('p', null, `${plural(data.letters.length, 'letter')} go out from your own address, in your name, one at a time and 3 to 9 minutes apart, within this mailbox's caps (${pace.cap_day} a day, ${pace.cap_week} a week). Each broker is written to once.`),
              h('ul', { class: 'plain-list' }, data.letters.slice(0, 12).map((l) => h('li', null, l.broker + ' ', measured(l.to)))), data.letters.length > 12 ? h('p', null, `and ${data.letters.length - 12} more.`) : null) });
          if (yes) { await attempt(() => api.post(`${base}/outbox/send`, { limit: data.letters.length }), (r) => (r.queued ? `${plural(r.sent.length, 'letter')} sent now; ${r.queued} more will follow, one at a time.` : `${plural(r.sent.length, 'letter')} sent. The clock is running.`)); load(); }
        }, { kind: 'primary' })
        : link('Add your mailbox app password to send from here', `#/p/${personId}/settings/mailbox`, { kind: 'secondary' });
      parts.push(h('div', { class: 'row row--between' }, h('p', { class: 'count' }, plural(data.letters.length, 'letter') + ' waiting'),
        h('div', { class: 'row' }, data.letters.length > 1 ? button('I sent them all myself', async () => {
          const yes = await confirmDialog({ title: 'Mark every letter as sent?', body: h('p', null, 'Only if every one really went out from your mail app. The legal clock starts now for each.'), confirm: 'Mark all sent' });
          if (yes && await confirmOverCap(pace, data.letters.length)) { await attempt(() => api.post(`${base}/outbox/mark-sent`, { refs: 'all', confirm_over_cap: true }), 'Marked as sent.'); load(); }
        }, { kind: 'quiet' }) : null, sendAll)));
      parts.push(h('ul', { class: 'letters' }, data.letters.map((item) => letterCard(ctx, item, load, pace))));
    } else {
      parts.push(empty('No letters are waiting. Write the next batch, and they appear here, ready to send.', button('Write the next 20 letters', () => write.click(), { kind: 'primary' })));
    }
    if (data.forms.length || data.custom_forms.length) {
      parts.push(panel('Forms to fill in', h('ul', { class: 'letters' },
        data.forms.map((form) => h('li', { class: 'letter-card' },
          h('div', { class: 'letter-card__head' }, h('h3', null, form.broker), measured(form.ref)),
          h('p', { class: 'muted' }, 'They want their own form. Paste the text below, do the CAPTCHA yourself and submit. Never upload an ID.'),
          h('div', { class: 'row' }, form.form_url ? link('Open their form', form.form_url, { external: true, kind: 'secondary' }) : null, copyButton('Copy the request text', form.text),
            button('I submitted it', () => attempt(() => api.post(`${base}/outbox/mark-sent`, { refs: form.ref }), 'Recorded. The clock is running.').then(load), { kind: 'primary', small: true })))),
        data.custom_forms.map((c) => h('li', { class: 'letter-card' },
          h('div', { class: 'letter-card__head' }, h('h3', null, c.site), measured('custom')),
          h('div', { class: 'row' }, link('Open their form', c.contact_form, { external: true, kind: 'secondary' }), copyButton('Copy the request text', c.form_text || ''),
            button('I submitted it', () => attempt(() => api.post(`${base}/custom/${c.id}/submitted`), 'Recorded.').then(load), { kind: 'primary', small: true })))))));
    }
    replace(body, ...parts);
  }
  await load();
  const later = debounce(load, 400);
  return onEvent((event) => { if (event.person_id === personId && event.type === 'state') later(); });
}

// Opening a letter in a mail app is the step before sending it by hand, so past a cap it asks first.
function guarded(el, pace, open) {
  el.addEventListener('click', async (event) => {
    if (!pace.over_cap) return;
    event.preventDefault();
    if (await confirmOverCap(pace)) open();
  });
  return el;
}

function letterCard(ctx, item, load, pace) {
  const pre = h('pre', { class: 'letter', hidden: true }, item.body);
  const toggle = button('Read the letter', () => { pre.hidden = !pre.hidden; toggle.textContent = pre.hidden ? 'Read the letter' : 'Hide the letter'; }, { kind: 'quiet', small: true });
  return h('li', { class: 'letter-card' },
    h('div', { class: 'letter-card__head' }, h('h3', null, item.broker), h('span', { class: 'muted' }, item.kind === 'request' ? 'first letter' : item.kind), measured(item.ref)),
    h('dl', { class: 'facts facts--inline' }, h('dt', null, 'To'), h('dd', null, measured(item.to)), h('dt', null, 'Subject'), h('dd', null, item.subject)),
    item.paste_needed ? h('p', { class: 'muted' }, 'This letter is too long for some mail apps to open in one go. If it opens empty, copy the letter and paste it in.') : null,
    h('div', { class: 'row' },
      guarded(link('Open in my mail app', item.mailto, { kind: 'secondary', small: true }), pace, () => { window.location.href = item.mailto; }),
      guarded(link('Open in Gmail', item.gmail, { kind: 'secondary', external: true, small: true }), pace, () => { window.open(item.gmail, '_blank', 'noopener,noreferrer'); }),
      copyButton('Copy address', item.to), copyButton('Copy subject', item.subject), copyButton('Copy letter', item.body),
      toggle,
      button('Mark sent', async () => {
        if (!await confirmOverCap(pace)) return;
        await attempt(() => api.post(`${ctx.base}/outbox/mark-sent`, { refs: item.label === 'request' ? item.ref : `${item.ref}:${item.label}`, confirm_over_cap: true }), 'Marked as sent. The clock is running.');
        load();
      }, { small: true })),
    pre);
}
