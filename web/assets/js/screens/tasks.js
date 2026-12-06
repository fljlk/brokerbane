import { api, onEvent } from '../api.js';
import { debounce, h, moment, relative, replace } from '../dom.js';
import { attempt, button, checkbox, chip, confirmDialog, empty, failed, field, input, link, loading, measured, pageHead, panel, select, table, textarea } from '../ui.js';

const RUN_TONE = { running: 'cool', succeeded: 'ok', failed: 'bad', waiting_approval: 'person', waiting_unlock: 'person', stopped: 'neutral', skipped: 'neutral' };
const DAYS = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'];

export async function render(ctx) {
  return ctx.params[0] === 'runs' && ctx.params[1] ? runDetail(ctx, ctx.params[1]) : overview(ctx);
}

async function overview(ctx) {
  const { root, base, personId } = ctx;
  const saved = h('div');
  const runs = h('div');
  const editor = h('div');
  replace(root, pageHead('Tasks', 'What brokerbane does on its own, and when. A task never sends without your approval unless you switched autonomy on.',
    button('New task', () => openEditor(ctx, editor, null, load), { kind: 'primary' })), h('div', { class: 'stack' }, editor, saved, runs));

  async function load() {
    let data;
    let history;
    replace(saved, loading(3));
    try { [data, history] = await Promise.all([api.get(`${base}/tasks`), api.get(`${base}/runs`)]); } catch (error) { replace(saved, failed(error, load)); return; }
    ctx.kinds = data.kinds;
    replace(saved, panel('Saved tasks', data.tasks.length ? table([
      { label: 'Task', cell: (t) => h('div', { class: 'cell-stack' }, h('strong', null, t.name), t.kind_text !== t.name ? h('span', { class: 'muted small' }, t.kind_text) : null) },
      { label: 'When', cell: (t) => t.schedule_text },
      { label: 'Next run', class: 'num', cell: (t) => t.enabled && t.next_run_at ? measured(`${moment(t.next_run_at)} (${relative(t.next_run_at)})`, 'measured--cool') : h('span', { class: 'muted' }, t.enabled ? 'by hand' : 'off') },
      { label: 'Last run', cell: (t) => t.last_run ? chip(t.last_run.status.replace('_', ' '), RUN_TONE[t.last_run.status]) : h('span', { class: 'muted' }, 'never') },
      { label: 'On', cell: (t) => { const c = checkbox('', t.enabled, { 'aria-label': `${t.name} on schedule` }); c.box.addEventListener('change', () => attempt(() => api.patch(`${base}/tasks/${t.id}`, { enabled: c.box.checked })).then(load)); return c.el; } },
      { label: '', cell: (t) => h('div', { class: 'row row--tight' },
        button('Run now', () => attempt(() => api.post(`${base}/tasks/${t.id}/run`), 'Started.').then(load), { small: true }),
        button('Edit', () => openEditor(ctx, editor, t, load), { kind: 'quiet', small: true }),
        button('Delete', async () => { if (await confirmDialog({ title: `Delete "${t.name}"?`, body: h('p', null, 'Its past runs stay listed.'), confirm: 'Delete', kind: 'secondary' })) { await attempt(() => api.del(`${base}/tasks/${t.id}`)); load(); } }, { kind: 'quiet', small: true })) },
    ], data.tasks, { caption: 'Saved tasks' }) : empty('No saved tasks. A weekly routine keeps your requests moving.', button('New task', () => openEditor(ctx, editor, null, load), { kind: 'primary' }))));
    replace(runs, panel('Runs', history.length ? table([
      { label: 'Started', class: 'num', cell: (r) => measured(moment(r.started_at), 'measured--cool') },
      { label: 'Kind', cell: (r) => r.kind.replace('_', ' ') },
      { label: 'Trigger', class: 'muted', cell: (r) => r.trigger },
      { label: 'Status', cell: (r) => chip(r.status.replace('_', ' '), RUN_TONE[r.status]) },
      { label: 'What happened', cell: (r) => r.summary || '' },
    ], history, { caption: 'Task runs', onRow: (r) => ctx.navigate(`p/${personId}/tasks/runs/${r.id}`) }) : empty('Nothing has run yet.')));
  }
  await load();
  const later = debounce(load, 300);
  return onEvent((event) => { if (event.person_id === personId && ['task', 'task_run'].includes(event.type)) later(); });
}

function scheduleFields(current) {
  const kind = current ? (current.every_hours ? 'every_hours' : current.daily ? 'daily' : current.weekly ? 'weekly' : 'monthly') : 'none';
  const type = select([['none', 'By hand only'], ['every_hours', 'Every few hours'], ['daily', 'Every day'], ['weekly', 'Every week'], ['monthly', 'Every month']], kind, { name: 'schedule' });
  const hours = input({ type: 'number', min: 1, max: 168, value: current?.every_hours || 24, inputmode: 'numeric' });
  const time = input({ type: 'time', value: current?.daily || current?.weekly?.time || current?.monthly?.time || '09:00' });
  const weekday = select(DAYS.map((d, i) => [String(i), d]), String(current?.weekly?.day ?? 0));
  const monthday = input({ type: 'number', min: 1, max: 28, value: current?.monthly?.day || 1, inputmode: 'numeric' });
  const parts = { hours: field('Hours between runs', hours), time: field('At', time), weekday: field('On', weekday), monthday: field('Day of the month (1 to 28)', monthday) };
  const show = () => {
    parts.hours.hidden = type.value !== 'every_hours';
    parts.time.hidden = !['daily', 'weekly', 'monthly'].includes(type.value);
    parts.weekday.hidden = type.value !== 'weekly';
    parts.monthday.hidden = type.value !== 'monthly';
  };
  type.addEventListener('change', show);
  show();
  const value = () => {
    if (type.value === 'every_hours') return { every_hours: Number(hours.value) };
    if (type.value === 'daily') return { daily: time.value };
    if (type.value === 'weekly') return { weekly: { day: Number(weekday.value), time: time.value } };
    if (type.value === 'monthly') return { monthly: { day: Number(monthday.value), time: time.value } };
    return null;
  };
  return { el: h('div', { class: 'grid-fields' }, field('Runs', type), Object.values(parts)), value };
}

function openEditor(ctx, editor, task, load) {
  const kinds = ctx.kinds || [];
  const kind = select(kinds.map((k) => [k.key, k.label]), task?.kind || 'routine', { disabled: !!task, name: 'kind' });
  const name = input({ value: task?.name || '', placeholder: 'A short name', autocomplete: 'off' });
  const limit = input({ type: 'number', min: 1, max: 200, value: task?.params?.limit || 20, inputmode: 'numeric' });
  const match = input({ value: task?.params?.match || '', placeholder: 'Only brokers whose name contains', autocomplete: 'off' });
  const send = checkbox('Also send the letters (waits for your approval unless autonomy is on)', !!task?.params?.send);
  const inbox = checkbox('Read replies from my mailbox first', !!task?.params?.read_inbox);
  const instruction = textarea({ rows: 4, placeholder: 'For example: read new replies and write the answers', value: task?.params?.instruction || '' });
  const schedule = scheduleFields(task?.schedule);
  const params = { limit: field('How many letters', limit), match: field('Broker name contains', match), send: send.el, inbox: inbox.el, instruction: field('What the agent should do', instruction) };
  const show = () => {
    params.limit.hidden = !['routine', 'write_letters', 'send'].includes(kind.value);
    params.match.hidden = kind.value !== 'write_letters';
    params.send.hidden = params.inbox.hidden = kind.value !== 'routine';
    params.instruction.hidden = kind.value !== 'agent';
  };
  kind.addEventListener('change', show);
  show();
  const form = h('form', { class: 'stack-s' }, h('div', { class: 'grid-fields' }, field('Kind', kind), field('Name', name)), Object.values(params), schedule.el,
    h('div', { class: 'row' }, button(task ? 'Save' : 'Create the task', null, { kind: 'primary', type: 'submit' }), button('Cancel', () => replace(editor), { kind: 'quiet' })));
  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    const body = { name: name.value.trim() || undefined, params: { limit: Number(limit.value), match: match.value.trim(), send: send.box.checked, read_inbox: inbox.box.checked, instruction: instruction.value.trim() }, schedule: schedule.value() };
    const saved = await attempt(() => task ? api.patch(`${ctx.base}/tasks/${task.id}`, body) : api.post(`${ctx.base}/tasks`, { ...body, kind: kind.value }), task ? 'Saved.' : 'Task created.');
    if (saved) { replace(editor); load(); }
  });
  replace(editor, panel(task ? `Edit "${task.name}"` : 'New task', form, { lead: true }));
  (task ? name : kind).focus();
}

async function runDetail(ctx, runId) {
  const { root, base, personId } = ctx;
  const body = h('div', { class: 'stack' });
  replace(root, h('p', { class: 'crumb' }, link('Tasks', `#/p/${personId}/tasks`)), body);
  const load = async () => {
    let run;
    try { run = await api.get(`${base}/runs/${runId}`); } catch (error) { replace(body, failed(error, load)); return; }
    replace(body,
      h('header', { class: 'page-head' }, h('div', null, h('h1', null, run.kind.replace('_', ' ')), h('p', { class: 'lead' }, chip(run.status.replace('_', ' '), RUN_TONE[run.status]), ' ', run.summary || ''))),
      panel('Details', h('dl', { class: 'facts' }, h('dt', null, 'Started'), h('dd', null, measured(moment(run.started_at), 'measured--cool')),
        h('dt', null, 'Finished'), h('dd', null, run.finished_at ? measured(moment(run.finished_at), 'measured--cool') : 'not yet'),
        h('dt', null, 'Trigger'), h('dd', null, run.trigger),
        run.conversation_id ? [h('dt', null, 'Conversation'), h('dd', null, link('Open the agent\'s steps', `#/p/${personId}/agent/${run.conversation_id}`))] : null)),
      run.status === 'waiting_unlock' ? panel('Waiting for unlock', h('p', null, 'This needs a secret (the mailbox password or the model key) and the vault is locked. It runs by itself once you unlock the vault with your password.'), { lead: true }) : null,
      run.status === 'waiting_approval' ? panel('Waiting for you', h('p', null, 'This run waits for your approval. ', link('Decide it on the Agent screen', `#/p/${personId}/agent`, { kind: 'primary' })), { lead: true }) : null,
      panel('Log', run.log ? h('pre', { class: 'log' }, run.log) : empty('Nothing logged yet.')));
  };
  await load();
  const later = debounce(load, 300);
  return onEvent((event) => { if (event.type === 'task_run' && event.run_id === runId) later(); });
}
