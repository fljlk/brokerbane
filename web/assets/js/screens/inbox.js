// The Inbox tracking section of Settings: which folders brokerbane reads (read-only), how often, the filter to create in the mail
// app (with copy buttons), the Reply-To sub-address, a separate forwarding mailbox, and what the last check found.
import { api } from '../api.js';
import { h, moment, plural, relative, replace } from '../dom.js';
import { attempt, button, checkbox, copyButton, empty, field, input, link, panel, region, select } from '../ui.js';

export function inboxPanel(ctx) {
  const body = h('div', { class: 'stack' });
  const load = () => region(body, () => api.get(`${ctx.base}/inbox`), (info) => view(ctx, info, load), { rows: 5 });
  load();
  return panel('Inbox tracking', body);
}

function view(ctx, info, reload) {
  if (!info.mailbox.address) return empty('Save your details above first. brokerbane reads the mailbox your address belongs to.');
  const s = info.settings;
  const root = h('div', { class: 'stack' });
  replace(root, settingsBlock(ctx, info, s, reload), filterBlock(info), foundBlock(ctx, info, reload));
  return root;
}

function settingsBlock(ctx, info, s, reload) {
  const readable = info.mailbox.can_read || s.forward.enabled;
  const on = checkbox('Read broker replies from my mailbox on a schedule', s.on);
  const hours = input({ type: 'number', min: 1, max: 168, inputmode: 'numeric', value: s.every_hours });
  const folders = input({ value: s.folders.filter((f) => f !== 'INBOX').join(', '), autocomplete: 'off', name: 'folders', placeholder: 'brokerbane' });
  const inbox = checkbox('Also read INBOX', s.folders.includes('INBOX'));
  const plus = checkbox(`Letters carry a Reply-To of my address with +brokerbane added`, s.plus, { disabled: !info.mailbox.plus_addressing });
  const fwdOn = checkbox('Track a separate forwarding mailbox instead', s.forward.enabled);
  const fwdAddress = input({ type: 'email', value: s.forward.address, autocomplete: 'off', name: 'forward-address' });
  const fwdHost = input({ value: s.forward.imap_host || '', autocomplete: 'off', placeholder: 'imap.example.com' });
  const fwdPort = input({ type: 'number', inputmode: 'numeric', value: s.forward.imap_port || '', placeholder: '993' });
  const fwdSecurity = select([['ssl', 'Encrypted from the start (SSL)'], ['starttls', 'Upgraded (STARTTLS)']], s.forward.imap_security || 'ssl');
  const fwdSecret = input({ type: 'password', autocomplete: 'off', name: 'forward-secret', placeholder: info.forward_password_stored ? 'stored: type to replace' : 'paste the app password' });
  const forward = h('div', { class: 'stack-s mail-block' }, h('h3', null, 'Forwarding mailbox'),
    h('p', null, 'A filter in your own mailbox forwards broker replies to a mailbox that only receives them, and brokerbane reads that one instead. Replies it forwards keep the broker as the sender, so they update your requests. ',
      'A reply you forward by hand comes from your own address, so it is only listed for you.'),
    h('div', { class: 'grid-fields' },
      field('Address of the forwarding mailbox', fwdAddress), field('Reading server (IMAP)', fwdHost, 'Leave empty if it is a provider brokerbane knows.'),
      field('Reading port', fwdPort), field('Reading security', fwdSecurity),
      field('App password of the forwarding mailbox', fwdSecret, 'Kept in the encrypted vault, never shown again. It is the only credential held when hands-off mode is on.')),
    info.forward_password_stored ? h('div', { class: 'row' }, button('Remove its password', async () => {
      if (await attempt(() => api.put(`${ctx.base}/inbox`, { remove_forward_password: true }), 'Removed.')) reload();
    }, { kind: 'quiet', small: true })) : null);
  const sync = () => { forward.hidden = !fwdOn.box.checked; };
  fwdOn.box.addEventListener('change', sync);
  sync();
  const form = h('form', { class: 'stack-s' },
    h('p', null, 'brokerbane opens only the folders you name, read-only: it cannot change, move or mark anything in your mailbox, and it never creates a folder. ',
      'The default is a folder called brokerbane, which a filter you set up fills (the steps are below). Reading INBOX works too, but brokerbane then looks at everything arriving there.'),
    readable ? null : h('p', { class: 'callout callout--person', role: 'note' }, `${info.mailbox.provider_name || 'This provider'} lets no other program read its mail. Track a forwarding mailbox instead, or paste each reply on its request page.`),
    info.microsoft_needs_reading ? h('p', { class: 'callout callout--person', role: 'note' }, 'Your Microsoft sign-in was made without permission to read mail. Sign in again under Mailbox and tick "Also let brokerbane read replies".') : null,
    on.el,
    h('div', { class: 'grid-fields' }, field('Check every N hours', hours, 'Default: 6.'), field('Folders to read', folders, 'Separate several with commas. Through Proton Bridge, write Folders/brokerbane.')),
    inbox.el, plus.el,
    info.mailbox.plus_addressing ? null : h('p', { class: 'muted small' }, `${info.mailbox.provider_name || 'This provider'} does not deliver an address with +brokerbane added to your own mailbox, so letters cannot carry one.`),
    fwdOn.el, forward,
    h('div', { class: 'row' }, button('Save', null, { kind: 'primary', type: 'submit' }),
      button('Check now', async () => {
        const started = await attempt(() => api.post(`${ctx.base}/inbox/check`), 'Reading started. The Tasks screen shows the result.');
        if (started) setTimeout(reload, 4000);
      }, { kind: 'secondary' })));
  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    const names = folders.value.split(',').map((f) => f.trim()).filter(Boolean);
    const body = { on: on.box.checked, every_hours: Number(hours.value), folders: [...names, ...(inbox.box.checked ? ['INBOX'] : [])], plus: plus.box.checked,
      forward: { enabled: fwdOn.box.checked, address: fwdAddress.value.trim(), imap_host: fwdHost.value.trim(), imap_port: fwdPort.value ? Number(fwdPort.value) : null, imap_security: fwdSecurity.value } };
    if (fwdSecret.value) body.forward_password = fwdSecret.value;
    if (await attempt(() => api.put(`${ctx.base}/inbox`, body), body.on ? `Saved. Replies are read every ${plural(body.every_hours, 'hour')}.` : 'Saved.')) { fwdSecret.value = ''; reload(); }
  });
  return h('section', { class: 'mail-block' }, form);
}

function copyLine(line) {
  return h('div', { class: 'copy-line' }, h('span', { class: 'muted small' }, line.label), h('pre', { class: 'copy-line__text' }, line.text), copyButton('Copy', line.text));
}

function filterBlock(info) {
  const g = info.guidance;
  if (!g.applicable) return h('section', { class: 'mail-block' }, h('h3', null, 'Filter'), g.notes.map((note) => h('p', null, note)));
  return h('section', { class: 'mail-block' },
    h('h3', null, `The filter to create in ${g.provider_name}`),
    h('p', null, 'It moves broker replies into the folder brokerbane reads: mail whose subject carries the reference every letter has (', h('span', { class: 'measured' }, `${g.reference}…]`), ')',
      g.subaddress ? [', mail sent to ', h('span', { class: 'measured' }, g.subaddress)] : null, ', and mail from a broker brokerbane has written to.'),
    h('ol', { class: 'steps' }, g.steps.map((step) => h('li', null, step))),
    g.lines.map(copyLine),
    g.domains.length ? h('div', { class: 'stack-s' },
      h('h3', null, `Brokers brokerbane has written to (${g.domains.length})`),
      g.domain_lines.length ? g.domain_lines.map(copyLine) : null,
      h('div', { class: 'row' }, copyButton('Copy all the domains', g.domains.join(', ')), copyButton('Copy them one per line', g.domains.join('\n')))) : h('p', { class: 'muted' }, 'No letter has gone out yet, so there are no broker domains to list. The reference in the subject is enough to start.'),
    g.notes.length ? h('ul', { class: 'plain-list' }, g.notes.map((note) => h('li', null, note))) : null);
}

function foundBlock(ctx, info, reload) {
  const last = info.last;
  const task = info.task;
  return h('section', { class: 'mail-block' },
    h('h3', null, 'What the last check found'),
    task ? h('p', { class: 'muted' }, `${task.schedule_text}${task.enabled && task.next_run_at ? `; next ${moment(task.next_run_at)} (${relative(task.next_run_at)})` : task.enabled ? '' : ' (off)'}. If the vault is locked, a check waits and runs when you unlock it.`) : null,
    last ? h('p', null, `${moment(last.at)}: ${plural(last.read, 'new reply', 'new replies')} read from ${last.folders.join(', ')}.`) : h('p', { class: 'muted' }, 'Nothing has been read yet.'),
    last && last.missing.length ? h('p', { class: 'callout callout--person', role: 'alert' }, `The folder ${last.missing.join(', ')} is not in your mailbox, so nothing was read. Create the folder and the filter above, or tick "Also read INBOX". brokerbane created nothing.`) : null,
    last && last.by_model ? h('p', null, `The reply classifier read ${plural(last.by_model, 'of them', 'of them')}; each request's notes say which.`) : null,
    last && last.disagreed && last.disagreed.length ? h('ul', { class: 'plain-list' }, last.disagreed.map((d) => h('li', null,
      h('strong', null, d.broker || d.ref), ` (${d.ref}): read as ${d.kind} by the classifier; the rules said ${d.rules_kind}. If the rules were right, teach a phrase from the reply.`))) : null,
    last && last.classifier_problems && last.classifier_problems.length ? h('p', { class: 'muted' }, `Reply classifier: ${last.classifier_problems.join('; ')}. The rules read those replies.`) : null,
    info.listed.length ? h('div', { class: 'stack-s' }, h('p', null, h('strong', null, 'Listed for you to read'), ' (they changed nothing):'),
      h('ul', { class: 'listed' }, info.listed.map((item) => h('li', null,
        h('p', null, h('strong', null, item.broker || 'Unknown broker'), item.subject ? [' ', h('span', { class: 'muted' }, item.subject)] : null),
        h('p', { class: 'muted' }, item.meaning),
        h('div', { class: 'row' }, item.ref ? link('Open the request', `#/p/${ctx.personId}/removals/${item.ref}`, { kind: 'secondary', small: true }) : null,
          button('Dismiss', async () => { if (await attempt(() => api.post(`${ctx.base}/inbox/listed/${item.id}/dismiss`))) reload(); }, { kind: 'quiet', small: true })))))) : null);
}
