// The only way the dashboard talks to the server. Every state-changing call carries the X-Brokerbane header,
// which a cross-site form cannot set; a 401 sends the person back to sign-in.

export class ApiError extends Error {
  constructor(message, status) { super(message); this.status = status; }
}

let onUnauthorized = () => {};
export function whenSignedOut(fn) { onUnauthorized = fn; }

async function call(method, path, body) {
  const options = { method, headers: { Accept: 'application/json' }, credentials: 'same-origin' };
  if (method !== 'GET') options.headers['X-Brokerbane'] = '1';
  if (body !== undefined) {
    options.headers['Content-Type'] = 'application/json';
    options.body = JSON.stringify(body);
  }
  let response;
  try {
    response = await fetch(path, options);
  } catch {
    throw new ApiError('The server cannot be reached. Check that brokerbane is running.', 0);
  }
  let data = null;
  try { data = await response.json(); } catch { /* an empty body */ }
  if (response.status === 401 && !path.startsWith('/api/auth/')) {
    onUnauthorized();
  }
  if (!response.ok) throw new ApiError((data && data.error) || `The server said ${response.status}.`, response.status);
  return data;
}

export const api = {
  get: (path) => call('GET', path),
  post: (path, body = {}) => call('POST', path, body),
  put: (path, body = {}) => call('PUT', path, body),
  patch: (path, body = {}) => call('PATCH', path, body),
  del: (path) => call('DELETE', path),
};

// Live updates. EventSource reconnects by itself; on every (re)connect the screen refetches, so a missed event
// only makes it late, never wrong.
const listeners = new Set();
let source = null;
export function onEvent(fn) { listeners.add(fn); return () => listeners.delete(fn); }
export function connectEvents() {
  if (source) return;
  source = new EventSource('/api/events');
  const fire = (event) => {
    let data = {};
    try { data = JSON.parse(event.data); } catch { return; }
    for (const fn of listeners) fn(data);
  };
  for (const type of ['run', 'message', 'approval', 'task', 'task_run', 'state', 'custom']) source.addEventListener(type, fire);
  source.addEventListener('open', () => { for (const fn of listeners) fn({ type: 'reconnected' }); });
}
export function disconnectEvents() { if (source) { source.close(); source = null; } }
