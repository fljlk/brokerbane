import { api, onEvent } from '../api.js';
import { day, debounce, h, plural, replace } from '../dom.js';
import { attempt, bucketChip, button, checkbox, chip, empty, failed, field, input, loading, measured, pageHead, panel, region, select, table, toast } from '../ui.js';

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
    region: select([['relevant', 'Where you live'], ['outside', 'Outside where you live'], ['all', 'Every region']], query.get('region') || 'relevant', { 'aria-label': 'Region' }),
    bucket: select([['', 'Every status'], ...store.instance.buckets.map((b) => [b.key, b.label]), ['skipped', 'Skipped by you']], query.get('bucket') || '', { 'aria-label': 'Status' }),
    category: select([['', 'Every category'], ['people_search', 'People search'], ['marketing', 'Marketing'], ['risk_identity', 'Risk and identity'], ['financial', 'Financial'],
      ['recruitment', 'Recruitment'], ['health', 'Health'], ['platform', 'Platform'], ['unknown', 'Unknown']], query.get('category') || '', { 'aria-label': 'Category' }),
    severity: select([['', 'Every severity'], ['high', 'High'], ['medium', 'Medium'], ['low', 'Low'], ['unknown', 'Unknown']], query.get('severity') || '', { 'aria-label': 'Severity' }),
    compliance: select([['', 'Any compliance'], ['compliant', 'Compliant'], ['inconsistent', 'Inconsistent'], ['resistant', 'Resistant'], ['not_rated', 'Not rated yet']], query.get('compliance') || '', { 'aria-label': 'Compliance' }),
    q: input({ type: 'search', placeholder: 'Broker name', value: query.get('q') || '', 'aria-label': 'Search brokers', autocomplete: 'off' }),
  };
  let offset = 0;
  const results = h('div');
  // Where brokers hold people: the person's place, how many cannot hold them, and the switch to write to every region anyway.
  // Only the sentence is redrawn, so the switch keeps keyboard focus when it is toggled.
  const reachText = h('div');
  const every = checkbox('Write to brokers in every region', false);
  every.box.addEventListener('change', () => attempt(() => api.post(`${base}/brokers/regions`, { every: every.box.checked }),
    every.box.checked ? 'Brokers in every region will be written to.' : 'Only brokers that can hold you will be written to.').then(load));
  const reach = h('div', null, reachText, every.el,
    h('p', { class: 'muted small' }, 'Regions come from the registry a company is listed in, the country domain of its own website or privacy address, or a reviewed entry read on its own pages. A broker that answers it holds only people elsewhere is set aside for you.'));
  function showReach(info) {
    every.box.checked = Boolean(info.every_region);
    replace(reachText, h('p', null, info.place_label ? `You live in: ${info.place_label}. ` : '',
      info.outside ? `${plural(info.outside, 'broker holds', 'brokers hold')} only people from elsewhere (most come from US state registries), so ${info.outside === 1 ? 'it is' : 'they are'} not written to or chased. Include one below if you know it holds your data.`
        : info.every_region ? 'You chose to write to brokers in every region, including those that hold only people elsewhere.'
          : 'Every broker on the list can hold people where you live.'));
  }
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
  panel('Where brokers hold people', reach), panel('Sources', [sources, importer]), h('div', { class: 'filters' }, Object.values(filters)), rule, results);

  async function load() {
    ctx.setQuery(Object.fromEntries(Object.entries(filters).map(([k, el]) => [k, el.value.trim()])));
    replace(results, loading(8));
    let data;
    try {
      const params = new URLSearchParams({ ...Object.fromEntries(Object.entries(filters).map(([k, el]) => [k, el.value.trim()])), limit: PAGE, offset });
      data = await api.get(`${base}/brokers?${params}`);
    } catch (error) { replace(results, failed(error, load)); return; }
    rule.querySelector('pre').textContent = data.severity_rule;
    if (data.regions) showReach(data.regions);
    if (!data.total) {
      replace(results, empty('No broker matches these filters.', button('Clear the filters', () => { for (const el of Object.values(filters)) el.value = ''; filters.region.value = 'all'; offset = 0; load(); })));
      return;
    }
    const pager = h('div', { class: 'row row--between' },
      h('p', { class: 'count', tabindex: '-1' }, `${plural(data.total, 'broker')}${data.total > PAGE ? `, showing ${offset + 1} to ${Math.min(offset + PAGE, data.total)}` : ''}`),
      h('div', { class: 'row' },
        offset > 0 ? button('Previous', () => { offset -= PAGE; load(); }, { small: true }) : null,
        offset + PAGE < data.total ? button('Next', () => { offset += PAGE; load(); }, { small: true }) : null));
    replace(results, pager, table([
      { label: 'Broker', cell: (r) => h('div', { class: 'cell-stack' }, r.ref ? h('a', { class: 'link', href: `#/p/${ctx.personId}/removals/${encodeURIComponent(r.ref)}` }, r.name) : h('span', null, r.name),
        r.email ? measured(r.email, 'measured--small') : h('span', { class: 'muted' }, 'form only')) },
      { label: 'Holds people in', cell: (r) => h('div', { class: 'cell-stack' }, h('span', { title: r.regions_why }, r.regions_label),
        r.included ? chip('Included by you', 'person') : r.out_of_region ? h('span', { class: 'muted small' }, 'Answered it holds only people elsewhere')
          : r.relevant ? null : h('span', { class: 'muted small' }, 'Not written to')) },
      { label: 'Category', cell: (r) => r.evidence ? h('a', { class: 'link', href: r.evidence, target: '_blank', rel: 'noopener noreferrer', title: 'Evidence for this category' }, r.category_label) : h('span', { class: 'muted' }, r.category_label) },
      { label: 'Severity', cell: (r) => h('div', { class: 'cell-stack' }, chip(r.severity, SEVERITY_TONE[r.severity]), h('span', { class: 'muted small' }, r.severity_reason)) },
      { label: 'Compliance', cell: (r) => chip(r.compliance_label, COMPLIANCE_TONE[r.compliance]) },
      { label: 'Answers in', class: 'num', cell: (r) => r.response_days === null ? '' : measured(`${r.response_days} d`) },
      { label: 'Status', cell: (r) => r.skipped ? chip('Skipped', 'neutral') : bucketChip(r.bucket, r.bucket_label) },
      { label: '', cell: (r) => h('div', { class: 'row' }, (!r.relevant || r.included) ? button(r.included ? 'Set back' : 'Include', () => attempt(
        () => api.post(`${base}/brokers/regions`, { key: r.key, include: !r.included }),
        r.included ? `${r.name} follows its regions again.` : `${r.name} will be written to.`).then(reloadKeepingFocus), { kind: 'quiet', small: true, title: r.included ? 'Write to it only if it holds people where you live' : 'Write to it even though it holds people elsewhere' }) : null,
      button(r.skipped ? 'Put back' : 'Skip', () => attempt(() => api.post(`${base}/brokers/skip`, { key: r.key, undo: r.skipped }),
        r.skipped ? `${r.name} is back on the list.` : `${r.name} will not be written to.`).then(reloadKeepingFocus), { kind: 'quiet', small: true })) },
    ], data.rows, { caption: 'Brokers' }),
    panel(null, h('p', { class: 'muted' }, 'Categories link to the evidence they come from. Response times and compliance count only requests made from this instance. Hover a region to see where it comes from.')));
  }
  // The row a button sat in may leave the filtered list, so keyboard focus goes to the count instead of the top of the page.
  async function reloadKeepingFocus() {
    await load();
    results.querySelector('.count')?.focus();
  }
  const later = debounce(() => { offset = 0; load(); }, 300);
  for (const el of Object.values(filters)) el.addEventListener(el.tagName === 'SELECT' ? 'change' : 'input', later);
  const soon = debounce(loadSources, 500);
  await Promise.all([load(), loadSources()]);
  return onEvent((event) => { if (event.person_id === ctx.personId && ['task_run', 'state'].includes(event.type)) soon(); });
}
