import { api, onEvent } from '../api.js';
import { debounce, h, plural, replace } from '../dom.js';
import { attempt, button, confirmDialog, copyButton, empty, failed, link, loading, measured, pageHead, panel, select } from '../ui.js';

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
    if (data.letters.length) {
      const sendAll = data.can_send
        ? button(`Send ${plural(data.letters.length, 'letter')} from my mailbox`, async () => {
          const yes = await confirmDialog({ title: 'Send from your mailbox?', confirm: 'Send them',
            body: h('div', { class: 'stack-s' }, h('p', null, `${plural(data.letters.length, 'letter')} go out now, from your own address, in your name. Each broker is written to once.`),
              h('ul', { class: 'plain-list' }, data.letters.slice(0, 12).map((l) => h('li', null, l.broker + ' ', measured(l.to)))), data.letters.length > 12 ? h('p', null, `and ${data.letters.length - 12} more.`) : null) });
          if (yes) { await attempt(() => api.post(`${base}/outbox/send`, { limit: data.letters.length }), (r) => `${plural(r.sent.length, 'letter')} sent. The clock is running.`); load(); }
        }, { kind: 'primary' })
        : link('Add your mailbox app password to send from here', `#/p/${personId}/settings`, { kind: 'secondary' });
      parts.push(h('div', { class: 'row row--between' }, h('p', { class: 'count' }, plural(data.letters.length, 'letter') + ' waiting'),
        h('div', { class: 'row' }, data.letters.length > 1 ? button('I sent them all myself', async () => {
          const yes = await confirmDialog({ title: 'Mark every letter as sent?', body: h('p', null, 'Only if every one really went out from your mail app. The legal clock starts now for each.'), confirm: 'Mark all sent' });
          if (yes) { await attempt(() => api.post(`${base}/outbox/mark-sent`, { refs: 'all' }), 'Marked as sent.'); load(); }
        }, { kind: 'quiet' }) : null, sendAll)));
      parts.push(h('ul', { class: 'letters' }, data.letters.map((item) => letterCard(ctx, item, load))));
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

function letterCard(ctx, item, load) {
  const pre = h('pre', { class: 'letter', hidden: true }, item.body);
  const toggle = button('Read the letter', () => { pre.hidden = !pre.hidden; toggle.textContent = pre.hidden ? 'Read the letter' : 'Hide the letter'; }, { kind: 'quiet', small: true });
  return h('li', { class: 'letter-card' },
    h('div', { class: 'letter-card__head' }, h('h3', null, item.broker), h('span', { class: 'muted' }, item.kind === 'request' ? 'first letter' : item.kind), measured(item.ref)),
    h('dl', { class: 'facts facts--inline' }, h('dt', null, 'To'), h('dd', null, measured(item.to)), h('dt', null, 'Subject'), h('dd', null, item.subject)),
    item.paste_needed ? h('p', { class: 'muted' }, 'This letter is too long for some mail apps to open in one go. If it opens empty, copy the letter and paste it in.') : null,
    h('div', { class: 'row' },
      link('Open in my mail app', item.mailto, { kind: 'secondary', small: true }),
      link('Open in Gmail', item.gmail, { kind: 'secondary', external: true, small: true }),
      copyButton('Copy address', item.to), copyButton('Copy subject', item.subject), copyButton('Copy letter', item.body),
      toggle,
      button('Mark sent', () => attempt(() => api.post(`${ctx.base}/outbox/mark-sent`, { refs: item.label === 'request' ? item.ref : `${item.ref}:${item.label}` }), 'Marked as sent. The clock is running.').then(load), { small: true })),
    pre);
}
