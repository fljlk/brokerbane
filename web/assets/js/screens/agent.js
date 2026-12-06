import { api, onEvent } from '../api.js';
import { debounce, h, moment, replace } from '../dom.js';
import { attempt, button, chip, confirmDialog, empty, failed, link, loading, measured, pageHead, panel, textarea } from '../ui.js';

const ACTIVE = ['running', 'waiting_approval', 'waiting_unlock'];

export async function render(ctx) {
  const { root, personId, store } = ctx;
  const approvalsEl = h('div');
  const listEl = h('nav', { class: 'convos', 'aria-label': 'Conversations' });
  const threadEl = h('section', { class: 'thread', 'aria-label': 'Conversation' });
  replace(root, pageHead('Agent', 'Tell it what you want done. It uses the same tools you do, shows every step, and asks you before anything leaves this server.',
    button('New conversation', () => newConversation(ctx), { kind: 'secondary' })),
  approvalsEl, h('div', { class: 'agent-layout' }, listEl, threadEl));

  if (!store.instance.llm_configured) {
    replace(threadEl, panel('Connect a language model first', h('div', { class: 'stack-s' },
      h('p', null, 'The agent needs a model: a local one (Ollama, LM Studio) keeps your details on your network; a hosted one (OpenAI, Anthropic, OpenRouter and others) receives them.'),
      link('Choose a model in Settings', `#/p/${personId}/settings/model`, { kind: 'primary' })), { lead: true }));
  }

  const loadApprovals = () => approvals(ctx, approvalsEl);
  const loadList = () => conversations(ctx, listEl);
  const conversationId = ctx.params[0];
  const loadThread = () => conversationId ? thread(ctx, threadEl, conversationId) : (store.instance.llm_configured ? replace(threadEl, empty('Pick a conversation, or start one.', button('Start a conversation', () => newConversation(ctx), { kind: 'primary' }))) : null);
  await Promise.all([loadApprovals(), loadList(), loadThread()]);
  const laterApprovals = debounce(loadApprovals, 200);
  const laterList = debounce(loadList, 400);
  const laterThread = debounce(loadThread, 150);
  return onEvent((event) => {
    if (event.type === 'reconnected') { laterApprovals(); laterList(); laterThread(); return; }
    if (event.person_id !== personId) return;
    if (event.type === 'approval') { laterApprovals(); laterThread(); }
    if (['run', 'message'].includes(event.type)) { laterList(); if (event.conversation_id === conversationId) laterThread(); }
  });
}

async function newConversation(ctx) {
  const created = await attempt(() => api.post(`${ctx.base}/conversations`));
  if (created) ctx.navigate(`p/${ctx.personId}/agent/${created.id}`);
}

async function approvals(ctx, el) {
  let rows;
  try { rows = await api.get(`/api/approvals?person=${ctx.personId}`); } catch (error) { replace(el, failed(error)); return; }
  if (!rows.length) { replace(el); return; }
  replace(el, h('section', { class: 'approvals', 'aria-label': 'Waiting for your approval' },
    h('h2', null, rows.length === 1 ? 'One action waits for your approval' : `${rows.length} actions wait for your approval`),
    rows.map((a) => approvalCard(a, () => approvals(ctx, el)))));
}

function approvalCard(approval, after) {
  const summary = approval.summary || {};
  const items = summary.items || [];
  return h('article', { class: 'approval' },
    h('div', { class: 'approval__head' }, h('h3', null, summary.title || approval.tool), chip(summary.class_label || '', 'person'), measured(moment(approval.created_at))),
    items.length ? h('ul', { class: 'approval__items' }, items.slice(0, 30).map((item) => h('li', null,
      item.broker ? [item.broker, ' ', measured(item.to || '', 'measured--small')] : item.field ? [h('span', { class: 'muted' }, item.field + ': '), item.value] : item.ref ? measured(item.ref) : JSON.stringify(item)))) : null,
    items.length > 30 ? h('p', { class: 'muted' }, `and ${items.length - 30} more`) : null,
    h('div', { class: 'row' },
      button('Approve', async () => { await attempt(() => api.post(`/api/approvals/${approval.id}`, { approve: true }), 'Approved.'); after(); }, { kind: 'primary' }),
      button('Decline', async () => { await attempt(() => api.post(`/api/approvals/${approval.id}`, { approve: false }), 'Declined. Nothing was done.'); after(); })));
}

async function conversations(ctx, el) {
  let rows;
  try { rows = await api.get(`${ctx.base}/conversations`); } catch (error) { replace(el, failed(error)); return; }
  const current = ctx.params[0];
  replace(el, rows.length ? h('ul', null, rows.map((c) => h('li', null,
    h('a', { href: `#/p/${ctx.personId}/agent/${c.id}`, class: 'convo', 'aria-current': c.id === current ? 'page' : null },
      h('span', { class: 'convo__title' }, c.title),
      h('span', { class: 'convo__meta' }, c.origin === 'task' ? 'from a task' : moment(c.updated_at), ACTIVE.includes(c.run_status) ? chip(c.run_status === 'running' ? 'working' : c.run_status === 'waiting_unlock' ? 'waits for unlock' : 'waits for you', c.run_status === 'running' ? 'cool' : 'person') : null)))))
    : h('p', { class: 'muted convos__empty' }, 'No conversations yet.'));
}

function stepView(message, approvalsByCall) {
  if (message.role === 'user') return h('div', { class: 'msg msg--you' }, h('span', { class: 'msg__who' }, 'You'), h('p', { class: 'msg__text' }, message.content));
  if (message.role === 'assistant') {
    return h('div', { class: 'msg msg--agent' },
      message.content ? [h('span', { class: 'msg__who' }, 'Agent'), h('p', { class: 'msg__text' }, message.content)] : null,
      (message.tool_calls || []).map((call) => {
        let args = {};
        try { args = JSON.parse(call.function.arguments || '{}'); } catch { args = { arguments: call.function.arguments }; }
        const shown = Object.entries(args).filter(([, v]) => v !== '' && v !== null).map(([k, v]) => `${k}: ${typeof v === 'string' ? v : JSON.stringify(v)}`).join(', ');
        const approval = approvalsByCall[call.id];
        return h('div', { class: 'step' }, h('span', { class: 'step__tool measured measured--cool' }, call.function.name), shown ? h('span', { class: 'step__args' }, shown) : null,
          approval && approval.status === 'pending' ? chip('waits for your approval', 'person') : approval ? chip(approval.status, approval.status === 'approved' ? 'ok' : 'neutral') : null);
      }));
  }
  if (message.role === 'tool') {
    const ok = message.meta?.ok !== false;
    const details = h('details', { class: 'step-result' }, h('summary', null, ok ? `${message.name}: done` : `${message.name}: ${message.meta?.declined ? 'declined' : 'failed'}`), h('pre', { class: 'log' }, prettyResult(message.content)));
    return h('div', { class: ['msg', 'msg--tool', !ok && 'msg--tool-failed'] }, details);
  }
  return null;
}

function prettyResult(text) {
  try { return JSON.stringify(JSON.parse(text), null, 1); } catch { return text || ''; }
}

async function thread(ctx, el, conversationId) {
  let c;
  if (!el.firstChild) replace(el, loading(4));
  try { c = await api.get(`${ctx.base}/conversations/${conversationId}`); } catch (error) { replace(el, failed(error, () => thread(ctx, el, conversationId))); return; }
  const run = c.runs[c.runs.length - 1];
  const active = run && ACTIVE.includes(run.status);
  const approvalsByCall = Object.fromEntries(c.approvals.map((a) => [a.tool_call_id, a]));
  const box = textarea({ rows: 3, placeholder: active ? 'The agent is working. Stop it, or wait.' : 'Write to the agent. Enter sends, Shift+Enter makes a new line.', disabled: active, 'aria-label': 'Message to the agent', name: 'message' });
  const send = async () => {
    const text = box.value.trim();
    if (!text) return;
    box.disabled = true;
    const ok = await attempt(() => api.post(`${ctx.base}/conversations/${conversationId}/messages`, { text }));
    if (ok) box.value = ''; else box.disabled = false;
    thread(ctx, el, conversationId);
  };
  box.addEventListener('keydown', (event) => { if (event.key === 'Enter' && !event.shiftKey) { event.preventDefault(); send(); } });
  const log = h('div', { class: 'messages', 'aria-live': 'polite' }, c.messages.map((m) => stepView(m, approvalsByCall)),
    run && run.status === 'running' ? h('p', { class: 'working' }, 'Working') : null,
    run && ['failed', 'stopped', 'waiting_unlock'].includes(run.status) && run.error ? h('p', { class: 'msg msg--note' }, run.error) : null,
    c.approvals.filter((a) => a.status === 'pending').map((a) => approvalCard(a, () => thread(ctx, el, conversationId))));
  replace(el,
    h('header', { class: 'thread__head' }, h('h2', null, c.title), h('div', { class: 'row row--tight' },
      active && ['running', 'waiting_unlock'].includes(run.status) ? button('Stop', () => attempt(() => api.post(`${ctx.base}/agent-runs/${run.id}/stop`), 'Stopping after the current step.').then(() => thread(ctx, el, conversationId))) : null,
      !active ? button('Delete', async () => {
        if (await confirmDialog({ title: 'Delete this conversation?', body: h('p', null, 'Its messages go. What the agent did stays done.'), confirm: 'Delete', kind: 'secondary' })) {
          await attempt(() => api.del(`${ctx.base}/conversations/${conversationId}`)); ctx.navigate(`p/${ctx.personId}/agent`);
        }
      }, { kind: 'quiet', small: true }) : null)),
    c.messages.length ? log : h('div', { class: 'messages' }, empty('Ask it anything about your removals. For example: "Get me started", "What did brokers answer this week?", or "Write to the people search sites first".')),
    h('form', { class: 'composer', onsubmit: (event) => { event.preventDefault(); send(); } }, box, button('Send', null, { kind: 'primary', type: 'submit', disabled: active })));
  log.lastElementChild?.scrollIntoView({ block: 'end' });
  if (!active) box.focus();
}
