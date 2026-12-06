// The reply classifier panel of Settings → Model: an optional model that reads the kind of broker replies the rules
// cannot (or every reply first), with its address, the opt-in for a public host, the data disclosure and a test on
// shipped, invented replies. The rules always remain: the model only fills in when it answers and is sure enough.
import { api } from '../api.js';
import { debounce, h, replace } from '../dom.js';
import { attempt, button, checkbox, failed, field, input, loading, panel, select, textarea } from '../ui.js';

const KIND_LABELS = {
  systemone: 'Jev interface (Laya, Kev, Jev)',
  endpoint: 'Classification endpoint (labels in, label out)',
  openai: 'OpenAI-compatible chat model',
  anthropic: 'Anthropic Messages API',
  agent: "The agent's own model",
};
const MODE_LABELS = {
  fill_gaps: 'Fill gaps: only replies the rules cannot read',
  model_first: 'Model first: every reply, the rules when it is unsure',
};
const STATUS_TEXT = (view) => (view.effective ? 'On: replies are read with this classifier.'
  : view.status === 'off' ? 'Off: replies are read by the rules and the phrases you taught.'
    : `Not in use: ${view.status}.`);

export function classifierPanel(ctx) {
  const body = h('div', { class: 'stack-s' }, loading(4));
  const load = async () => {
    replace(body, loading(4));
    try {
      replace(body, form(ctx, await api.get('/api/settings/classifier'), load));
    } catch (error) { replace(body, failed(error, load)); }
  };
  load();
  return panel('Reply classifier', body);
}

function form(ctx, view, reload) {
  const locked = new Set(view.locked || []);
  const presets = view.presets || [];
  const on = checkbox('Use a classifier to read broker replies', view.enabled, { disabled: locked.has('enabled') });
  const preset = select([['', 'Fill in from…'], ...presets.map((p) => [p.id, p.name])], '', { disabled: locked.has('kind') && locked.has('base_url') });
  const kind = select(view.kinds.map((k) => [k, KIND_LABELS[k] || k]), view.kind, { disabled: locked.has('kind') });
  const url = input({ type: 'url', value: view.base_url || '', placeholder: 'http://localhost:8000', disabled: locked.has('base_url'), autocomplete: 'off' });
  const model = input({ value: view.model || '', placeholder: 'optional for Laya', disabled: locked.has('model'), autocomplete: 'off', list: 'classifier-models' });
  const models = h('datalist', { id: 'classifier-models' });
  const listStatus = h('p', { class: 'field__help', 'aria-live': 'polite' });
  const CHAT = ['openai', 'anthropic'];
  const key = input({ type: 'password', autocomplete: 'off', placeholder: view.key_set ? 'stored: type to replace' : 'API key, if the service needs one', disabled: view.key_source === 'environment' });
  const labels = textarea({ rows: 3, placeholder: 'DELETED = done\nNOT_FOUND = no_record', disabled: locked.has('label_map'),
    text: Object.entries(view.label_map || {}).map(([label, kindName]) => `${label} = ${kindName}`).join('\n') });
  const mode = select(view.modes.map((m) => [m, MODE_LABELS[m] || m]), view.mode, { disabled: locked.has('mode') });
  const threshold = input({ type: 'number', min: 0, max: 1, step: 0.05, value: view.threshold, inputmode: 'decimal', disabled: locked.has('threshold') });
  const timeout = input({ type: 'number', min: 1, max: 300, step: 1, value: view.timeout, inputmode: 'numeric', disabled: locked.has('timeout') });
  const note = h('p', { class: 'muted small', 'aria-live': 'polite' });
  const disclosure = h('p', { class: ['callout', view.local ? 'callout--ok' : 'callout--person'], 'aria-live': 'polite' },
    view.disclosure || 'Enter an address to see where replies would be read.');
  const agree = checkbox(view.host ? `Send broker replies to ${view.host}` : 'Send broker replies to this address', Boolean(view.agreed_host && view.agreed_host === view.host),
    { disabled: locked.has('remote_ok') });
  const agreeRow = h('div', { hidden: view.local || !view.host }, agree.el,
    h('p', { class: 'field__help' }, 'Needed for an address outside your network. It clears if the address moves to another host.'));
  const labelsField = h('div', { hidden: view.kind !== 'endpoint' }, field('Label map', labels, 'One per line: the label your model returns = the reply kind it means. Kinds: ' + view.reply_kinds.join(', ') + '.'));
  const status = h('p', { role: 'status', class: view.effective ? 'ok-text' : 'field__help' }, STATUS_TEXT(view));
  const results = h('div', { 'aria-live': 'polite' }, h('p', { class: 'field__help' }, 'The test reads about twenty invented broker replies (none of yours) and shows how many the model, the rules and your chosen setting get right.'));
  let host = view.host;

  const parseLabels = () => Object.fromEntries(labels.value.split('\n').map((line) => line.split('=').map((part) => part.trim()))
    .filter((pair) => pair.length === 2 && pair[0] && pair[1]));
  const values = () => ({
    kind: kind.value, base_url: url.value.trim(), model: model.value.trim(), mode: mode.value,
    threshold: Number(threshold.value), timeout: Number(timeout.value),
    ...(kind.value === 'endpoint' ? { label_map: parseLabels() } : {}),
    ...(key.value ? { api_key: key.value } : {}),
  });
  // chat kinds list their models, as the agent's connection does; the classifier's own key, never the agent's
  const listModels = async () => {
    listStatus.className = 'field__help';
    listStatus.textContent = 'Asking the endpoint for its models…';
    try {
      const r = await api.post('/api/classifier/models', { kind: kind.value, base_url: url.value.trim(), ...(key.value ? { api_key: key.value } : {}) });
      replace(models, (r.models || []).map((name) => h('option', { value: name })));
      listStatus.className = r.ok && r.models.length ? 'ok-text' : r.ok ? 'field__help' : 'bad-text';
      listStatus.textContent = !r.ok ? `${r.message} You can still type the model name.`
        : r.models.length ? `${r.models.length} model${r.models.length === 1 ? '' : 's'} listed. Pick one, or type another name.` : 'The endpoint lists no models. Type the model name.';
      if (r.ok && r.models.length) model.focus();
    } catch (error) { replace(models); listStatus.className = 'bad-text'; listStatus.textContent = `${error.message} You can still type the model name.`; }
  };
  const listButton = button('List models', listModels, { small: true });
  const listRow = h('div', { class: 'row', hidden: !CHAT.includes(view.kind) || locked.has('model') }, listButton, listStatus);
  const editable = (value) => Object.fromEntries(Object.entries(value).filter(([k]) => !locked.has(k)));

  // the status describes the saved setting; once the form says otherwise, it says so
  const showStatus = () => {
    const edited = on.box.checked !== Boolean(view.enabled) || kind.value !== view.kind || url.value.trim() !== (view.base_url || '');
    status.textContent = edited ? `Not saved yet. Until you save: ${STATUS_TEXT(view)}` : STATUS_TEXT(view);
    status.className = !edited && view.effective ? 'ok-text' : 'field__help';
  };
  on.box.addEventListener('change', showStatus);

  // the disclosure and the opt-in follow the address as it is edited, worded by the server from the address alone
  const refresh = debounce(async () => {
    labelsField.hidden = kind.value !== 'endpoint';
    listRow.hidden = !CHAT.includes(kind.value) || locked.has('model');
    url.disabled = locked.has('base_url') || kind.value === 'agent';
    showStatus();
    try {
      const { disclosure: said } = await api.get(`/api/classifier/disclosure?kind=${encodeURIComponent(kind.value)}&base_url=${encodeURIComponent(url.value.trim())}`);
      disclosure.textContent = said ? said.text : 'Enter an address to see where replies would be read.';
      disclosure.className = ['callout', said && said.local ? 'callout--ok' : 'callout--person'].join(' ');
      agreeRow.hidden = !said || said.local;
      if (said && said.host !== host) {  // another host: the agreement was for the old one
        host = said.host;
        agree.box.checked = false;
        agree.el.lastChild.textContent = `Send broker replies to ${said.host}`;
      }
    } catch { /* the saved wording stays */ }
  }, 300);
  url.addEventListener('input', refresh);
  kind.addEventListener('change', refresh);
  preset.addEventListener('change', () => {
    const p = presets.find((item) => item.id === preset.value);
    if (!p) return;
    if (!locked.has('kind')) kind.value = p.kind;
    if (!locked.has('base_url')) url.value = p.base_url;
    if (!locked.has('model')) model.value = p.model || '';
    note.textContent = p.note || '';
    refresh();
  });
  url.disabled = locked.has('base_url') || view.kind === 'agent';

  const pct = (n, total) => `${n} of ${total}`;
  const showReport = (r) => {
    if (!r) { replace(results); return; }
    if (!r.ok) { replace(results, h('p', { class: 'bad-text', role: 'alert' }, r.failure.message)); return; }
    const conf = (c) => (typeof c === 'number' ? c.toFixed(2) : '–');
    replace(results,
      h('p', null, `Model alone: ${pct(r.model_right, r.total)} right. Rules alone: ${pct(r.rules_right, r.total)}. `,
        h('strong', null, `With your setting (${MODE_LABELS[r.mode].split(':')[0].toLowerCase()}, threshold ${r.threshold}): ${pct(r.chosen_right, r.total)}.`),
        ` Slowest answer: ${r.slowest.toFixed(2)} s.`),
      h('div', { class: 'table-wrap', tabindex: 0, role: 'region', 'aria-label': 'Test results' },
        h('table', { class: 'table' },
          h('thead', null, h('tr', null, h('th', null, 'Reply (invented)'), h('th', null, 'Expected'), h('th', null, 'Model'), h('th', { class: 'num' }, 'Confidence'), h('th', null, 'Rules'), h('th', null, 'Used'))),
          h('tbody', null, r.samples.map((s) => h('tr', null,
            h('td', { class: 'muted' }, s.text.length > 70 ? `${s.text.slice(0, 69)}…` : s.text),
            h('td', null, s.expected),
            h('td', { class: s.model === s.expected ? 'ok-text' : 'bad-text' }, s.model),
            h('td', { class: 'num' }, conf(s.confidence)),
            h('td', { class: s.rules === s.expected ? 'ok-text' : 'bad-text' }, s.rules),
            h('td', { class: s.chosen === s.expected ? 'ok-text' : 'bad-text' }, s.chosen)))))));
  };

  const el = h('form', { class: 'stack-s', id: 'classifier-panel' },
    h('p', null, 'Broker replies are read by rules and by the phrases you teach. A classification model can read the ones the rules cannot. It only names the kind of reply; addresses, links and answers stay with brokerbane. If it is off, down or unsure, the rules decide.'),
    on.el,
    h('div', { class: 'grid-fields' },
      field('Fill in from', preset), field('Kind', kind), field('Address', url, kind.value === 'agent' ? "The agent's address is used." : null),
      field('Model', model, 'Leave empty if the server has only one.'),
      field('API key', key, view.key_source === 'environment' ? 'Set by the environment.' : 'Kept in the vault. Never shown again.'),
      field('When the model is asked', mode, 'Fill gaps is safer for a model not trained on broker replies.'),
      field('Threshold', threshold, 'Below this confidence, the rules decide. The test scores are a better guide than the number itself.'),
      field('Timeout (seconds)', timeout)),
    models,
    listRow,
    note,
    labelsField,
    locked.size ? h('p', { class: 'muted' }, 'Some values are set by the environment and cannot be changed here.') : null,
    disclosure,
    agreeRow,
    status,
    h('div', { class: 'row' },
      button('Test with sample replies', async () => {
        replace(results, h('p', { class: 'field__help' }, 'Reading the sample replies…'));
        const r = await attempt(() => api.post('/api/settings/classifier/test', values()));
        showReport(r);
      }),
      button('Save', null, { kind: 'primary', type: 'submit' }),
      view.key_source === 'stored' ? button('Remove the key', async () => { await attempt(() => api.put('/api/settings/classifier', { api_key: null }), 'Key removed.'); reload(); }, { kind: 'quiet' }) : null),
    results);
  el.addEventListener('submit', async (event) => {
    event.preventDefault();
    const payload = editable({ enabled: on.box.checked, ...values() });
    if (!agreeRow.hidden && !locked.has('remote_ok')) payload.agree = agree.box.checked;
    const saved = await attempt(() => api.put('/api/settings/classifier', payload), 'Saved.');
    if (saved) { key.value = ''; reload(); }
  });
  return el;
}
