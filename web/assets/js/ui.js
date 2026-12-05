// Shared pieces of every screen: controls, the four states of a data region, chips, tables, dialogs and toasts.
import { h, replace } from './dom.js';

let fieldCount = 0;

export function button(label, onClick, { kind = 'secondary', type = 'button', disabled = false, small = false, title } = {}) {
  const el = h('button', { type, class: ['btn', `btn--${kind}`, small && 'btn--small'], disabled, title }, label);
  if (onClick) {
    el.addEventListener('click', async (event) => {
      if (el.dataset.busy) return;
      el.dataset.busy = '1';
      el.setAttribute('aria-busy', 'true');
      try { await onClick(event); } finally { delete el.dataset.busy; el.removeAttribute('aria-busy'); }
    });
  }
  return el;
}

export function link(label, href, { external = false, kind, small = false } = {}) {
  return h('a', { href, class: kind ? ['btn', `btn--${kind}`, small && 'btn--small'] : 'link', ...(external ? { target: '_blank', rel: 'noopener noreferrer' } : {}) }, label);
}

export function field(label, input, help) {
  const id = input.id || `f${++fieldCount}`;
  input.id = id;
  const helpId = help ? `${id}-help` : null;
  if (helpId) input.setAttribute('aria-describedby', helpId);
  return h('div', { class: 'field' }, h('label', { for: id }, label), input, help ? h('p', { class: 'field__help', id: helpId }, help) : null);
}

export function input(attrs = {}) {
  return h('input', { class: 'input', type: 'text', ...attrs });
}

export function textarea(attrs = {}) {
  return h('textarea', { class: 'input input--area', rows: 6, ...attrs });
}

export function select(options, value, attrs = {}) {
  const el = h('select', { class: 'input', ...attrs });
  for (const option of options) {
    const [key, label] = Array.isArray(option) ? option : [option.key, option.label];
    el.append(h('option', { value: key, selected: String(key) === String(value ?? '') }, label));
  }
  return el;
}

export function checkbox(label, checked, attrs = {}) {
  const box = h('input', { type: 'checkbox', class: 'check', checked, ...attrs });
  return { box, el: h('label', { class: 'check-label' }, box, h('span', null, label)) };
}

export function panel(title, body, { actions, lead = false, tone } = {}) {
  return h('section', { class: ['panel', lead && 'panel--lead', tone && `panel--${tone}`] },
    title || actions ? h('header', { class: 'panel__head' }, title ? h('h2', null, title) : null, actions ? h('div', { class: 'panel__actions' }, actions) : null) : null,
    h('div', { class: 'panel__body' }, body));
}

// The four states of a region that loads data.
export function loading(rows = 3) {
  return h('div', { class: 'skeleton', 'aria-busy': 'true', 'aria-label': 'Loading' }, Array.from({ length: rows }, () => h('div', { class: 'skeleton__row' })));
}

export function empty(text, action) {
  return h('div', { class: 'empty' }, h('p', null, text), action || null);
}

export function failed(error, retry) {
  return h('div', { class: 'failed', role: 'alert' }, h('p', null, error?.message || String(error)), retry ? button('Try again', retry, { small: true }) : null);
}

export async function region(el, load, render, { rows = 3 } = {}) {
  replace(el, loading(rows));
  try {
    const data = await load();
    replace(el, render(data));
  } catch (error) {
    replace(el, failed(error, () => region(el, load, render, { rows })));
  }
}

const BUCKET_TONE = { not_started: 'neutral', in_progress: 'cool', needs_you: 'person', monitoring: 'ok', completed: 'ok', skipped: 'neutral' };
export function bucketChip(bucket, label) {
  return h('span', { class: ['chip', `chip--${BUCKET_TONE[bucket] || 'neutral'}`] }, label);
}

export function chip(label, tone = 'neutral') {
  return h('span', { class: ['chip', `chip--${tone}`] }, label);
}

export function table(columns, rows, { onRow, caption } = {}) {
  const head = h('thead', null, h('tr', null, columns.map((c) => h('th', { scope: 'col', class: c.class }, c.label))));
  const body = h('tbody', null, rows.map((row) => {
    const tr = h('tr', { class: onRow ? 'row--link' : null }, columns.map((c) => h('td', { class: c.class }, c.cell(row))));
    if (onRow) {
      tr.tabIndex = 0;
      tr.addEventListener('click', (event) => { if (!event.target.closest('a,button,input,select')) onRow(row); });
      tr.addEventListener('keydown', (event) => { if (event.key === 'Enter') onRow(row); });
    }
    return tr;
  }));
  return h('div', { class: 'table-wrap', tabindex: '0', role: 'region', 'aria-label': caption || 'Table' }, h('table', { class: 'table' }, caption ? h('caption', { class: 'visually-hidden' }, caption) : null, head, body));
}

export function dl(pairs) {
  return h('dl', { class: 'facts' }, pairs.filter(Boolean).map(([term, value]) => [h('dt', null, term), h('dd', null, value ?? '')]));
}

export function measured(text, extra) {
  return h('span', { class: ['measured', extra] }, text);
}

// A confirm dialog: a destructive or outward action is confirmed, never silently done.
export function confirmDialog({ title, body, confirm = 'Confirm', kind = 'primary', typed }) {
  return new Promise((resolve) => {
    const typedInput = typed ? input({ autocomplete: 'off', 'aria-label': `Type ${typed} to confirm` }) : null;
    const ok = button(confirm, () => { if (typed && typedInput.value.trim() !== typed) { typedInput.focus(); return; } close(true); }, { kind });
    const cancel = button('Cancel', () => close(false));
    const dialog = h('dialog', { class: 'dialog', 'aria-labelledby': 'dialog-title' },
      h('h2', { id: 'dialog-title' }, title), h('div', { class: 'dialog__body' }, body),
      typed ? field(`Type "${typed}" to confirm`, typedInput) : null,
      h('div', { class: 'dialog__actions' }, cancel, ok));
    function close(value) { dialog.close(); dialog.remove(); resolve(value); }
    dialog.addEventListener('cancel', (event) => { event.preventDefault(); close(false); });
    document.body.append(dialog);
    dialog.showModal();
    (typedInput || cancel).focus();
  });
}

export function toast(text, tone = 'info') {
  const el = h('div', { class: ['toast', `toast--${tone}`] }, text);
  document.getElementById('toasts').append(el);
  setTimeout(() => el.remove(), tone === 'error' ? 8000 : 4500);
}

export async function attempt(fn, done) {
  try {
    const result = await fn();
    if (done) toast(typeof done === 'function' ? done(result) : done, 'ok');
    return result;
  } catch (error) {
    toast(error.message || String(error), 'error');
    return undefined;
  }
}

export function copyButton(label, text) {
  return button(label, async () => {
    try { await navigator.clipboard.writeText(text); toast('Copied.', 'ok'); } catch { toast('Copying was blocked by the browser. Select the text instead.', 'error'); }
  }, { small: true });
}

export function pageHead(title, lead, actions) {
  return h('header', { class: 'page-head' }, h('div', null, h('h1', null, title), lead ? h('p', { class: 'lead' }, lead) : null),
    actions ? h('div', { class: 'page-head__actions' }, actions) : null);
}
