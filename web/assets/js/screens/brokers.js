import { api, onEvent } from '../api.js';
import { day, debounce, h, plural, replace } from '../dom.js';
import { attempt, bucketChip, button, chip, empty, failed, field, input, loading, measured, pageHead, panel, region, select, table, toast } from '../ui.js';

const SEVERITY_TONE = { high: 'bad', medium: 'person', low: 'neutral', unknown: 'neutral' };
const COMPLIANCE_TONE = { compliant: 'ok', inconsistent: 'person', resistant: 'bad', not_rated: 'neutral' };
const PAGE = 100;
const KIND_LABEL = { registry: 'Official registry', reviewed: 'Reviewed additions', platforms: 'Platforms', imported: 'Imported by you' };

// Reads a chosen file as text and hands it on. The file dialog can be dismissed without an answer, so nothing waits for it.
function pickFile(accept, then) {
  const picker = h('input', { type: 'file', accept, hidden: true });
  picker.addEventListener('change', async () => {
    const [file] = picker.files;
    picker.remove();
    if (file) await then(file.name, await file.text());
  });
  document.body.append(picker);
  picker.click();
}

function importResult(r) {
  const parts = [`${plural(r.imported, 'broker')} imported`];
  if (r.skipped) parts.push(`${plural(r.skipped, 'row')} skipped (no name, or no email and no rights page)`);
  if (r.already_listed) parts.push(`${r.already_listed} already on the list`);
  return `${parts.join(', ')}.`;
}

export async function render(ctx) {
  const { root, base, query, store } = ctx;
  const filters = {
    bucket: select([['', 'Every status'], ...store.instance.buckets.map((b) => [b.key, b.label]), ['skipped', 'Skipped by you']], query.get('bucket') || '', { 'aria-label': 'Status' }),
    category: select([['', 'Every category'], ['people_search', 'People search'], ['marketing', 'Marketing'], ['risk_identity', 'Risk and identity'], ['financial', 'Financial'],
      ['recruitment', 'Recruitment'], ['health', 'Health'], ['platform', 'Platform'], ['unknown', 'Unknown']], query.get('category') || '', { 'aria-label': 'Category' }),
    severity: select([['', 'Every severity'], ['high', 'High'], ['medium', 'Medium'], ['low', 'Low'], ['unknown', 'Unknown']], query.get('severity') || '', { 'aria-label': 'Severity' }),
    compliance: select([['', 'Any compliance'], ['compliant', 'Compliant'], ['inconsistent', 'Inconsistent'], ['resistant', 'Resistant'], ['not_rated', 'Not rated yet']], query.get('compliance') || '', { 'aria-label': 'Compliance' }),
    q: input({ type: 'search', placeholder: 'Broker name', value: query.get('q') || '', 'aria-label': 'Search brokers', autocomplete: 'off' }),
  };
  let offset = 0;
  const results = h('div');
  const rule = h('details', { class: 'rule' }, h('summary', null, 'How severity is decided'), h('pre', { class: 'rule__text' }, ''));
  const sources = h('div');
  async function loadSources() {
    await region(sources, () => api.get(`${base}/brokers/sources`), (data) => {
      const none = data.total ? null : empty('The list has no brokers yet. Refresh the list from the registries, or import a file below.');
      return [none, table([
        { label: 'Source', cell: (r) => h('div', { class: 'cell-stack' }, h('span', null, r.name), chip(KIND_LABEL[r.kind] || r.kind)) },
        { label: 'Brokers', class: 'num', cell: (r) => measured(String(r.count)) },
        { label: 'Last refreshed or imported', cell: (r) => r.updated_at ? day(r.updated_at) : h('span', { class: 'muted' }, r.by_hand ? 'Not imported yet' : 'Not refreshed yet') },
        { label: 'Where it comes from', cell: (r) => r.file_name ? h('span', null, `File ${r.file_name}`) : r.page
          ? h('a', { class: 'link', href: r.page, target: '_blank', rel: 'noopener noreferrer' }, 'Official page')
          : h('span', { class: 'muted' }, r.kind === 'imported' ? 'Imported' : 'Shipped with this tool') },
        { label: '', cell: (r) => r.by_hand ? button(r.count ? 'Import a newer file' : 'Import file', () => pickFile('.csv,text/csv', (name, text) => attempt(
          () => api.post(`${base}/brokers/sources/${encodeURIComponent(r.key)}/import`, { text, file_name: name }), importResult).then(() => { loadSources(); load(); })),
        { kind: 'quiet', small: true, title: "Download the file from the registry's own page, then choose it here." }) : null },
      ], data.sources, { caption: 'Sources of the broker list' })];
    }, { rows: 4 });
  }
  const importName = input({ placeholder: 'For example: Community list', maxlength: 60, autocomplete: 'off' });
  const importer = h('details', { class: 'rule' }, h('summary', null, 'Import a list of brokers'),
    h('div', { class: 'submit-row' },
      field('Source name', importName, 'Shown as "imported by you" with this name.'),
      button('Choose a CSV or JSON file', () => {
        if (!importName.value.trim()) { importName.focus(); toast('Give the list a name first.', 'error'); return; }
        pickFile('.csv,.json,text/csv,application/json', (name, text) => attempt(
          () => api.post(`${base}/brokers/import`, { source: importName.value.trim(), text, file_name: name }), importResult).then((r) => { if (r) { loadSources(); load(); } }));
      })),
    h('p', { class: 'muted small' }, 'Columns: name, email, website, rights_url. A row needs a name and an email or a rights page; other rows are skipped and counted. A company already on the list is not added twice.'));
  replace(root, pageHead('Brokers', 'Every company on the list: what it is, how much it matters, and how it has treated your requests here. Figures come only from this instance.',
    button('Refresh the list', () => attempt(() => api.post(`${base}/brokers/refresh`), 'Refreshing the broker list from the registries.'))),
  panel('Sources', [sources, importer]), h('div', { class: 'filters' }, Object.values(filters)), rule, results);

  async function load() {
    ctx.setQuery(Object.fromEntries(Object.entries(filters).map(([k, el]) => [k, el.value.trim()])));
    replace(results, loading(8));
    let data;
    try {
      const params = new URLSearchParams({ ...Object.fromEntries(Object.entries(filters).map(([k, el]) => [k, el.value.trim()])), limit: PAGE, offset });
      data = await api.get(`${base}/brokers?${params}`);
    } catch (error) { replace(results, failed(error, load)); return; }
    rule.querySelector('pre').textContent = data.severity_rule;
    if (!data.total) {
      replace(results, empty('No broker matches these filters.', button('Clear the filters', () => { for (const el of Object.values(filters)) el.value = ''; offset = 0; load(); })));
      return;
    }
    const pager = h('div', { class: 'row row--between' },
      h('p', { class: 'count' }, `${plural(data.total, 'broker')}${data.total > PAGE ? `, showing ${offset + 1} to ${Math.min(offset + PAGE, data.total)}` : ''}`),
      h('div', { class: 'row' },
        offset > 0 ? button('Previous', () => { offset -= PAGE; load(); }, { small: true }) : null,
        offset + PAGE < data.total ? button('Next', () => { offset += PAGE; load(); }, { small: true }) : null));
    replace(results, pager, table([
      { label: 'Broker', cell: (r) => h('div', { class: 'cell-stack' }, r.ref ? h('a', { class: 'link', href: `#/p/${ctx.personId}/removals/${encodeURIComponent(r.ref)}` }, r.name) : h('span', null, r.name),
        r.email ? measured(r.email, 'measured--small') : h('span', { class: 'muted' }, 'form only')) },
      { label: 'Category', cell: (r) => r.evidence ? h('a', { class: 'link', href: r.evidence, target: '_blank', rel: 'noopener noreferrer', title: 'Evidence for this category' }, r.category_label) : h('span', { class: 'muted' }, r.category_label) },
      { label: 'Severity', cell: (r) => h('div', { class: 'cell-stack' }, chip(r.severity, SEVERITY_TONE[r.severity]), h('span', { class: 'muted small' }, r.severity_reason)) },
      { label: 'Compliance', cell: (r) => chip(r.compliance_label, COMPLIANCE_TONE[r.compliance]) },
      { label: 'Answers in', class: 'num', cell: (r) => r.response_days === null ? '' : measured(`${r.response_days} d`) },
      { label: 'Status', cell: (r) => r.skipped ? chip('Skipped', 'neutral') : bucketChip(r.bucket, r.bucket_label) },
      { label: '', cell: (r) => button(r.skipped ? 'Put back' : 'Skip', () => attempt(() => api.post(`${base}/brokers/skip`, { key: r.key, undo: r.skipped }),
        r.skipped ? `${r.name} is back on the list.` : `${r.name} will not be written to.`).then(load), { kind: 'quiet', small: true }) },
    ], data.rows, { caption: 'Brokers' }),
    panel(null, h('p', { class: 'muted' }, 'Categories link to the evidence they come from. Response times and compliance count only requests made from this instance.')));
  }
  const later = debounce(() => { offset = 0; load(); }, 300);
  for (const el of Object.values(filters)) el.addEventListener(el.tagName === 'SELECT' ? 'change' : 'input', later);
  const soon = debounce(loadSources, 500);
  await Promise.all([load(), loadSources()]);
  return onEvent((event) => { if (event.person_id === ctx.personId && ['task_run', 'state'].includes(event.type)) soon(); });
}
