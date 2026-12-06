// The language-model panel of Settings: provider choice with its note, the address, the model (typed or picked
// from what the endpoint lists), local server discovery, sign-in with OpenRouter and the data disclosure.
import { api } from '../api.js';
import { debounce, h, replace } from '../dom.js';
import { attempt, button, confirmDialog, field, input, panel, select } from '../ui.js';

// What the person sees when OpenRouter sends them back (the callback's outcome, in the address).
const SIGN_IN_OUTCOMES = {
  connected: ['ok', 'Signed in with OpenRouter. A key is stored and never shown. Choose a model and save.'],
  expired: ['bad', 'That sign-in took too long, or did not start from here. Press "Sign in with OpenRouter" to start again.'],
  refused: ['bad', 'OpenRouter did not accept the sign-in. It may refuse plain-HTTP addresses on a home network. Paste an API key below instead.'],
  unreachable: ['bad', 'OpenRouter could not be reached. Try again, or paste an API key below.'],
  failed: ['bad', 'OpenRouter answered without a key. Try again, or paste an API key below.'],
};

let listCount = 0;

export function modelPanel(ctx, settings, reload) {
  const llm = settings.llm;
  const locked = new Set(llm.locked || []);
  const presets = settings.presets;
  const presetById = (id) => presets.find((p) => p.id === id);
  const preset = select([['', 'Choose a provider'], ...presets.map((p) => [p.id, p.name])], llm.preset || '', { name: 'preset', disabled: locked.size === 3 });
  const kind = select([['openai', 'OpenAI-compatible API'], ['anthropic', 'Anthropic Messages API']], llm.kind || 'openai', { disabled: locked.has('kind') });
  const url = input({ type: 'url', value: llm.base_url || '', placeholder: 'https://… or http://localhost:11434/v1', disabled: locked.has('base_url'), autocomplete: 'off' });
  const listId = `models-${++listCount}`;
  const model = input({ value: llm.model || '', placeholder: 'model name', disabled: locked.has('model'), autocomplete: 'off', list: listId });
  const models = h('datalist', { id: listId });
  const key = input({ type: 'password', autocomplete: 'off', placeholder: llm.key_set ? 'stored: type to replace' : 'API key, if the provider needs one', disabled: llm.key_source === 'environment' });
  const note = h('p', { class: 'muted small', 'aria-live': 'polite' });
  const listStatus = h('p', { class: 'field__help', 'aria-live': 'polite' });
  const found = h('div', { 'aria-live': 'polite' });
  const result = h('p', { 'aria-live': 'polite' });
  const disclosure = h('p', { class: ['callout', llm.local ? 'callout--ok' : 'callout--person'], 'aria-live': 'polite' }, llm.disclosure || 'Choose a provider to see who would receive your details.');
  const signin = h('div', { class: 'stack-s' });

  const say = (el, tone, text) => { el.textContent = text; el.className = tone === 'ok' ? 'ok-text' : tone === 'bad' ? 'bad-text' : 'field__help'; };
  const values = () => ({ preset: preset.value || undefined, kind: kind.value, base_url: url.value.trim(), model: model.value.trim(), ...(key.value ? { api_key: key.value } : {}) });

  // the disclosure is worded by the server from the address alone, and follows the address as it is edited
  const refreshDisclosure = debounce(async () => {
    try {
      const { disclosure: said } = await api.get(`/api/llm/disclosure?kind=${encodeURIComponent(kind.value)}&base_url=${encodeURIComponent(url.value.trim())}`);
      disclosure.textContent = said ? said.text : 'Enter an address to see who would receive your details.';
      disclosure.className = ['callout', said && said.local ? 'callout--ok' : 'callout--person'].join(' ');
    } catch { /* the saved wording stays */ }
  }, 300);

  const showSignIn = () => {
    const p = presetById(preset.value);
    if (!p || !p.signin) { replace(signin); return; }
    const status = h('p', { 'aria-live': 'polite' });
    replace(signin,
      h('p', null, 'Sign in at OpenRouter instead of copying a key. You approve on their page, and brokerbane stores the key it returns. You can revoke it from your OpenRouter account.'),
      h('div', { class: 'row' }, button('Sign in with OpenRouter', async () => {
        const started = await attempt(() => api.post('/api/llm/openrouter/start'));
        if (!started) return;
        if (started.warning) {
          const go = await confirmDialog({ title: 'Continue to OpenRouter?', confirm: 'Continue', kind: 'secondary', body: h('p', null, started.warning) });
          if (!go) return;
        }
        status.textContent = 'Taking you to OpenRouter…';
        window.location.assign(started.url);
      })),
      h('p', { class: 'field__help' }, 'If OpenRouter refuses this address, paste a key in the API key field instead.'), status);
  };

  const applyPreset = () => {
    const p = presetById(preset.value);
    note.textContent = p ? p.note || '' : '';
    if (p) {
      if (!locked.has('kind')) kind.value = p.kind;
      if (!locked.has('base_url')) url.value = p.base_url;
      if (!locked.has('model')) model.placeholder = p.model_placeholder || 'model name';
      if (!llm.key_set && llm.key_source !== 'environment') key.placeholder = p.key_required ? 'API key (this provider needs one)' : 'API key, if the server needs one';
      refreshDisclosure();
    }
    replace(models);
    say(listStatus, 'info', '');
    showSignIn();
  };
  preset.addEventListener('change', applyPreset);
  url.addEventListener('input', refreshDisclosure);
  kind.addEventListener('change', refreshDisclosure);
  note.textContent = (presetById(llm.preset) || {}).note || '';
  showSignIn();

  // the model list: the endpoint's own, with free typing kept
  const fillModels = (names) => replace(models, names.map((name) => h('option', { value: name })));
  const listModels = async () => {
    say(listStatus, 'info', 'Asking the endpoint for its models…');
    try {
      const r = await api.post('/api/llm/models', { kind: kind.value, base_url: url.value.trim(), ...(key.value ? { api_key: key.value } : {}) });
      if (!r.ok) { fillModels([]); say(listStatus, 'bad', `${r.message} You can still type the model name.`); return; }
      fillModels(r.models);
      say(listStatus, r.models.length ? 'ok' : 'info', r.models.length
        ? `${r.models.length} model${r.models.length === 1 ? '' : 's'} listed. Pick one, or type another name.`
        : 'The endpoint lists no models. Type the model name.');
      if (r.models.length) { model.focus(); }
    } catch (error) { fillModels([]); say(listStatus, 'bad', `${error.message} You can still type the model name.`); }
  };
  const useServer = (server) => {
    const p = presetById(server.id);
    preset.value = p ? p.id : '';
    if (!locked.has('kind')) kind.value = 'openai';
    if (!locked.has('base_url')) url.value = server.base_url;
    note.textContent = '';
    fillModels(server.models);
    say(listStatus, server.models.length ? 'ok' : 'info', server.models.length ? `${server.label}: ${server.models.length} model${server.models.length === 1 ? '' : 's'} listed. Pick one.` : `${server.label} lists no models yet. Type the model name.`);
    showSignIn();
    refreshDisclosure();
    model.focus();
  };
  const discover = async (explicit) => {
    if (explicit) replace(found, h('p', { class: 'field__help' }, 'Looking on this computer…'));
    try {
      const { servers } = await api.post('/api/llm/discover');
      if (!servers.length) {
        replace(found, explicit ? h('p', { class: 'field__help' }, 'No local model server answered. Start Ollama, LM Studio, vLLM, llama.cpp or Jan, then try again.') : null);
        return;
      }
      replace(found, h('p', { class: 'field__help' }, 'Local servers that answered:'),
        h('ul', { class: 'found' }, servers.map((server) => h('li', { class: 'row row--between' },
          h('span', null, server.label, h('span', { class: 'muted' }, ` (${server.models.length} model${server.models.length === 1 ? '' : 's'})`)),
          button('Use it', () => useServer(server), { kind: 'quiet', small: true })))));
    } catch (error) { replace(found, h('p', { class: 'bad-text', role: 'alert' }, `Could not look for local servers: ${error.message}`)); }
  };

  const outcome = ctx.query && ctx.query.get('openrouter');
  const outcomeEl = h('p', { role: 'status', 'aria-live': 'polite' });
  if (outcome && SIGN_IN_OUTCOMES[outcome]) {
    say(outcomeEl, ...SIGN_IN_OUTCOMES[outcome]);
    if (ctx.setQuery) ctx.setQuery({});
  }

  const form = h('form', { class: 'stack-s', id: 'model-panel' },
    h('p', null, 'The agent needs a language model it can call tools with. Any OpenAI-compatible endpoint works (OpenAI, Google Gemini, OpenRouter, Groq, Mistral, Together, Ollama, LM Studio, vLLM, llama.cpp, Jan), and so does the Anthropic API. A local model keeps your details on your network.'),
    outcomeEl,
    h('div', { class: 'grid-fields' }, field('Provider', preset), field('Kind', kind), field('Address', url),
      field('Model', model, 'Type a name, or list what the endpoint offers.'), field('API key', key, llm.key_source === 'environment' ? 'Set by the environment.' : 'Kept in a file only this server can read. Never shown again.')),
    models,
    note,
    h('div', { class: 'row' },
      button('List models', async () => { await Promise.all([listModels(), discover(false)]); }, { small: true }),
      button('Find local servers', () => discover(true), { small: true })),
    listStatus,
    found,
    signin,
    locked.size ? h('p', { class: 'muted' }, 'Some values are set by the environment and cannot be changed here.') : null,
    disclosure,
    h('div', { class: 'row' },
      button('Test the connection', async () => {
        result.textContent = 'Testing…';
        const r = await attempt(() => api.post('/api/settings/llm/test', values()));
        result.textContent = r ? r.message : '';
        result.className = r && r.ok ? 'ok-text' : 'bad-text';
      }),
      button('Save', null, { kind: 'primary', type: 'submit' }),
      llm.key_source === 'stored' ? button('Remove the key', async () => { await attempt(() => api.put('/api/settings/llm', { api_key: null }), 'Key removed.'); reload(); }, { kind: 'quiet' }) : null),
    result);
  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    const saved = await attempt(() => api.put('/api/settings/llm', values()), 'Saved.');
    if (saved) { key.value = ''; await ctx.refreshInstance(); reload(); }
  });
  const section = panel('Language model', form);
  if (outcome && SIGN_IN_OUTCOMES[outcome]) setTimeout(() => section.scrollIntoView({ block: 'start' }), 0);
  return section;
}
