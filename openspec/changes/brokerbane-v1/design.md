# Design

## Context

See proposal.md for the motivation. What shapes the approach:

- Upstream f*ck_data_brokers (forked at commit a5554a1, 5 December 2026) is a stdlib-only package of about 2,900 lines in small modules (`storage`, `person`, `templates`, `registry`, `outbound`, `records`, `pages`, `formcheck`, `roster`, `replies`, `inbound`, `tracker`, `mcp_server`, `commands`, `menu`, `cli`), with its broker lists in `data/`. `mcp_server.call_tool(name, args)` dispatches 19 tools over a JSON state dict and saves it; the tools' names, descriptions and parameters live in `mcp_server.TOOLS`.
- It reads `FDB_HOME` for its data folder and `FDB_SMTP_PASS` / `FDB_SMTP_*` / `FDB_IMAP_HOST` from the environment, and its re-request delay is a module constant `tracker.AGAIN_DAYS` (180). It serialises runs with a file lock per home folder, but counts holders in a process-wide global, which is wrong for threads acting for different people.
- The engine already enforces the substantive rules (minimum details in letters, no ID, no link clicking, never "deleted"); brokerbane must not weaken them.
- Target hosts are small home servers (StartOS on x86 and ARM), so the image must be small and need no other service.
- The person may use a local model (Ollama, LM Studio) with weaker tool calling than hosted models.
- The bundled broker list carries name, email, website, rights page and source, but no category or data disclosures; those must come from somewhere else.
- The feature set mirrors what reviews and the help centre describe for Incogni (statuses Not started / In progress / Completed / Monitoring, recurring requests every 60 to 90 days, severity and compliance per broker, custom removals, family plan, monthly report). Incogni's figures are pooled across its customers; ours can only come from this instance.

## Goals / Non-Goals

**Goals:**

- Own the removal core: fork it once with credit, change it where the product needs (per-person context, no secrets in the environment), and keep upstream fixes portable by changing as little of each module as the product needs.
- One process, one port, one data directory, three Python dependencies.
- An agent loop that works with any OpenAI-compatible endpoint and with Anthropic, behind one interface, testable with a fake provider.
- A UI with no build step, served by the same process.

**Non-Goals:**

- Horizontal scaling, several workers or several users.
- A plugin system for tools beyond the engine's.
- Replacing the engine's send page and forms page; the dashboard links to them as a fallback.

## Decisions

### 1. Layout

```
NOTICE             credit: upstream project, licence, forked commit
POLICY.md          upstream policy, kept
brokerbane/        the service (Python package)
  core/            the forked removal core (upstream modules + data/), plus context.py
  config.py        environment + saved settings, precedence env > saved > default
  engine.py        EngineGateway: per-person lock and context, read-only views
  journal.py       request state-change journal (diff after every engine call)
  people.py        household: people, current person, per-person folders
  monitoring.py    re-request interval, status buckets
  insights.py      categories, severity rule, compliance, response times
  registry_flags.py  reads disclosure columns from the California registry CSV
  custom.py        custom removals, safe page fetcher, contact extraction
  reports.py       monthly reports, email to the person
  data/broker_meta.json  reviewed categories with evidence links
  tools.py         tool catalogue (from engine TOOLS) + action classes
  vault.py         secrets file, redaction
  db.py            SQLite schema and queries
  llm/             base.py (interface), openai.py, anthropic.py, presets.py
  agent.py         agent loop, run state machine, approvals
  tasks.py         task kinds, scheduler loop, runs
  auth.py          password hash, sessions, throttling, CSRF header check
  api/             FastAPI routers: auth, status, requests, outbox, brokers, tasks,
                   agent, approvals, settings, events (SSE)
  app.py           app factory, static files, lifespan (scheduler start/stop)
  cli.py           `brokerbane serve`, `brokerbane cli ...`, `brokerbane mcp`
web/               index.html, css/ (tokens.css, base.css, app.css), js/ (ES modules), fonts/
tests/             pytest: core/ (ported upstream tests), gateway, tools, agent (fake provider), approvals, tasks, auth, api
scripts/           upstream_changes.py
Dockerfile, compose.yaml, pyproject.toml
```

### 2. The fork and the gateway: an explicit context per operation

`brokerbane/core/` is upstream's package copied at a5554a1 with its `data/` lists. The changes are deliberately narrow so upstream fixes stay easy to port:

- `core/context.py` holds a `contextvars.ContextVar` with the operation's `home` (the person's folder), `mail` (password, SMTP host, port, user, SSL, IMAP host) and `again_days`. Every former environment read (`FDB_HOME`, `FDB_SMTP_*`, `FDB_IMAP_HOST`) and `tracker.AGAIN_DAYS` goes through it; outside a context it falls back to the environment, so the core's own CLI and MCP server behave as upstream's do.
- `storage.one_at_a_time` keeps its file lock but counts holders per context instead of in a process-wide global.
- Messages that tell the person to "set FDB_SMTP_PASS" read the same in the CLI and point to Settings in the service.

The gateway runs every operation as `gateway.run(person, fn)`: it takes that person's `threading.Lock`, enters a context built from the person's folder, stored mailbox settings and re-request interval (a very large value when the cycle is off), runs `fn` (usually `mcp_server.call_tool`), records the journal (decision 10), and is called from async code through `anyio.to_thread.run_sync`, so the event loop never blocks on SMTP or registry downloads. The context is entered inside the worker thread, so nothing depends on how context is copied between threads. Read-only views call `storage.load()` and shape the dict (requests joined with brokers, `records.unsent(state)` for the outbox, `tracker.status(state)` for the summary) under the same lock.

*Alternatives:* depending on the PyPI package `fuck-data-brokers` unchanged (clean updates, but the per-person folder, password and interval would still go through process-wide environment variables and a module constant); a subprocess per call (clean isolation, 100+ ms per call, and the agent makes many); a long-lived MCP subprocess over stdio (a protocol hop for no gain).

### 3. Storage

- Core: one `state.json` and `outbox/` per person under `<data>/people/<id>/engine`, written only by core functions.
- brokerbane: one SQLite file `<data>/brokerbane.db` (stdlib `sqlite3`, WAL mode) with tables `settings`, `people`, `request_events` (the journal), `custom_removals`, `reports`, `conversations`, `messages`, `runs` (agent runs), `approvals`, `tasks`, `task_runs`, `sessions`, `login_attempts`; every per-person row carries `person_id`. Schema versioned with a `PRAGMA user_version` migration list.
- Secrets: `<data>/secrets.json`, mode 0600, holding `llm_api_key`, `smtp_password` per person id, `password_hash`, `session_key`. Kept out of SQLite so a database dump or a bug report never carries them.

*Alternative:* everything in SQLite. Rejected to keep secrets in a file whose permissions we control and that is easy to exclude from backups.

### 4. LLM interface

One internal message format, the OpenAI Chat Completions shape (`system` / `user` / `assistant` with `tool_calls` / `tool` messages), because most providers speak it and it maps cleanly to Anthropic.

```
class Provider:
    async def complete(messages, tools, *, max_tokens, timeout) -> Completion
        # Completion: text, tool_calls [ {id, name, arguments(dict)} ], stop_reason, usage
    async def test() -> TestResult
```

- `OpenAIProvider`: `POST {base_url}/chat/completions` via httpx, `tools=[{type:function, function:{name, description, parameters}}]`, `tool_choice=auto`. Arguments arrive as a JSON string; malformed JSON becomes a tool error fed back to the model, not a crash (common with small local models).
- `AnthropicProvider`: `POST https://api.anthropic.com/v1/messages` (base URL overridable), converting system prompt to the top-level `system`, assistant `tool_calls` to `tool_use` blocks and `tool` messages to `tool_result` blocks inside a user turn, and merging consecutive same-role turns as the API requires.
- Presets are data (`llm/presets.py`): name, kind, base URL, whether a key is required, a docs link. No model names are hard-coded as defaults; the field shows an example placeholder per preset, because model catalogues change faster than releases.
- Timeouts: 120 s per completion by default (`BROKERBANE_LLM_TIMEOUT`), since local models on small servers are slow.

*Alternatives:* LiteLLM or LangChain (heavy dependency trees, frequent breaking changes, and much more than two wire formats need); OpenAI-compatible only (Anthropic's own compatibility layer exists but drops features; a native adapter is about 150 lines).

### 5. Agent loop as a resumable state machine

A run is a row in `runs` with `status` in `running | waiting_approval | done | failed | stopped` and a `step` counter. The loop:

1. Build messages: system prompt (engine rules + `fdb_status` snapshot + today's date + autonomy), then the conversation's stored messages.
2. `provider.complete(...)`. Store the assistant message. No tool calls → run `done`.
3. For each tool call: look up its class (`tools.py`). If approval is needed by the policy (spec action-approval), insert an `approvals` row with the call's id, name and arguments plus a human summary (for `fdb_send`, the list of brokers from `unsent()`), set the run `waiting_approval`, and return. Otherwise run it through the gateway, store a `tool` message with the JSON result (redacted, truncated to 12 kB for the model while the full result stays in the database).
4. Loop until done, the step limit (default 24), stop requested, or an error.

Deciding an approval executes (or declines) that one tool call, stores its `tool` message, and re-enters the loop at step 3 for any remaining calls of the same assistant message, then step 2. Because all state is in SQLite, resuming after a restart is the same code path.

Agent runs execute as asyncio tasks inside the process; a `stop` flag is checked between steps. Events (step started, tool result, approval created, message, run finished) are published on an in-process event bus and streamed to the browser over Server-Sent Events at `/api/events`; the browser also refetches on reconnect, so missing an event never leaves the UI wrong.

The system prompt restates the engine's MCP `instructions` and tool rules, and adds: use only figures tools returned; say "they say deleted"; never put secrets or ask for them in chat (Settings holds them).

Extra agent tools beyond the engine: `bb_list_requests(bucket?, overdue?)`, `bb_get_request(ref)` and `bb_list_brokers(filters)` (read-only views); `bb_create_task(kind, schedule, params)` classed `records`, so "do this every week" works from chat; `bb_custom_removal(url, note?)` (routine: creates the entry and runs the contact search) and `bb_confirm_custom_contact(id, email | form_url)` (records). A conversation belongs to one person, and every tool runs for that person.

### 6. Tasks and scheduler

A task is a row (`kind`, `params` JSON, `schedule` JSON or null, `enabled`, `next_run_at`, `last_run_id`). One asyncio loop wakes every 30 seconds, picks enabled tasks with `next_run_at <= now` that are not running, starts each as an asyncio task, and computes the next time from now (so missed runs collapse into one). Every task belongs to one person. Schedules: `{"every_hours": N}`, `{"daily": "HH:MM"}`, `{"weekly": {"day": 0-6, "time": "HH:MM"}}`, `{"monthly": {"day": 1-28, "time": "HH:MM"}}`, evaluated in the instance time zone with `zoneinfo` (the image ships `tzdata`).

Engine task kinds map to `call_tool`:

| kind | engine call |
|---|---|
| routine | `fdb_routine(limit, read_inbox)`, then `fdb_send` if `send` is set, under the approval policy |
| refresh_brokers | `fdb_import_brokers` |
| write_letters | `fdb_write_letters(limit, match)` |
| send | `fdb_send(limit)` under the approval policy |
| check_inbox | `fdb_check_inbox` |
| chase | `fdb_chase` |
| report | build last month's report (decision 14), email it if switched on |
| agent | new conversation with the instruction, run the agent loop |

Re-requests need no task kind of their own: the routine and `write_letters` call the engine's `prepare()`, which already re-asks brokers whose deletion is older than `AGAIN_DAYS`, and the gateway sets that from the person's interval.

A send that needs approval in a task creates the same `approvals` row (with `task_run_id` instead of `run_id`); approving it executes the send and closes the task run.

*Alternative:* APScheduler or cron in the container. Rejected: one more dependency for three schedule shapes, and cron would need a second process and a way to report back.

### 7. Web UI: static, no build, Hallmark Console theme

- Plain HTML, CSS and ES modules served from `web/` by FastAPI `StaticFiles`; a hash router (`#/requests?state=sent`) keeps filters in the URL without server routes. A small `api.js` wraps `fetch` (adds the `X-Brokerbane` header, handles 401 by showing sign-in) and an `events.js` wraps `EventSource`.
- No framework: six screens of tables, forms and a chat do not justify a toolchain, and a public project is easier to audit and contribute to without one. Components are small render functions returning DOM via a tiny `h()` helper; no `innerHTML` with server data (letters and broker replies are untrusted text).
- Design follows Hallmark's app-screen scope with the dealt theme **Console** (graphite colourway, deal seed `self-hosted-dashboard-agent-makes-5d5b·c3292563·2026-12-01·r0`): graphite ground in three steps, hairline panels, Host Grotesk for reading and Atkinson Hyperlegible Mono for what the system wrote (references, dates, deadlines, counts). Its two meanings map onto the product: **amber is the person** (your action, your approval, the primary control) and **cool blue is the machine** (agent steps, engine readings, schedules). `theme.mjs scaffold console --scope app` writes `tokens.css` and `base.css`; `sloplint --scope app --render` gates the result.
- Information architecture borrowed from removal services, look our own: Overview (status buckets first, like a removal service's progress summary), Removals (the automated request list with reference, broker, status, last update, deadline), Custom removals, Brokers (the overview with category, severity, compliance and filters), then brokerbane's own Outbox, Tasks, Agent, Reports and Settings. No logo, illustration, colour, layout detail or copy is taken from any commercial product.
- Signature: the request trail, each request's journal drawn as an audit trail on a spine, with what you did in amber, what the agent and engine did in cool, and what the broker said in ink. The Overview leads with the status buckets, each count with the engine's own words beneath.
- Shell: nine destinations earn a sidebar (Hallmark's threshold is about seven), with the person switcher and approvals badge at its head; it collapses to a menu under 60rem.
- Fonts are vendored as woff2 under `web/fonts/` (both OFL) so the browser makes no outside request.

### 8. Auth

`hashlib.scrypt` (n=2^15, r=8, p=1) with a random salt for the password; sessions are random 32-byte tokens stored hashed in `sessions` with expiry, sent as cookie `bb_session` (HttpOnly, SameSite=Strict, Secure when the request came over HTTPS). Every non-GET API call must carry `X-Brokerbane: 1`; browsers do not let a cross-site form set custom headers, and SameSite=Strict covers the rest. Login attempts are counted per client address in `login_attempts`.

### 9. Packaging

- `pyproject.toml` with dependencies `fastapi`, `uvicorn` (without the `standard` extras), `httpx`, plus `tzdata` for platforms without a zone database; console script `brokerbane`. The core's `data/` lists and the `web/` folder ship as package data.
- `Dockerfile`: `python:3.12-slim`, multi-arch via buildx, non-root user `brokerbane` (uid 1000), `VOLUME /data`, `EXPOSE 8080`, `HEALTHCHECK` on `/healthz`, entrypoint `brokerbane serve --host 0.0.0.0`.
- `compose.yaml` example with an optional Ollama service commented out.
- `brokerbane cli [--person ID] <args>` runs the core's own command line in that person's context, so `docker exec ... brokerbane cli status` works, and `brokerbane mcp [--person ID]` serves the core's stdio MCP for outside AI clients.

### 10. Journal: the source for timing, compliance and reports

The engine keeps each request's current state and a free-text log, but not a reliable history of when each state was reached. After every engine call, inside the lock, the gateway compares each request's `state`, `sent_at`, `due_at`, `reminded` and `answers` with the previous snapshot and appends rows to `request_events (person_id, ref, broker_key, from_state, to_state, at, detail)`. Snapshots are rebuilt from `state.json` on start, so a change made with the engine CLI between runs is still journalled (dated at discovery, marked `seen_late`).

*Alternative:* parsing the engine's log lines. Rejected: they are prose with day precision, and their wording is not a contract.

### 11. Household

`people (id, display_name, created_at, reinterval_days, report_email)`; ids are short random strings used in folder names. The current person is part of the URL (`#/p/<id>/removals`) so a reload or a shared link keeps it; the API takes `person_id` on every per-person route. A new instance creates one person. `FDB_SMTP_PASS` from the environment applies to the first person only, since each person sends from their own mailbox. Removing a person deletes their folder, rows and secret in one step after the name check.

### 12. Monitoring and status buckets

The bucket is computed from the engine state and the person's interval:

| engine state | bucket |
|---|---|
| no request, `draft` | Not started |
| `sent`, `acknowledged`, `answered` | In progress |
| `form`, `id_wall`, `refused`, `bounced` | Needs you |
| `done`, `no_record` | Monitoring (cycle on, next request = answer date + interval) or Completed (cycle off) |

The answer date comes from the journal. The interval is clamped to 30 to 365 days; the default 90 sits inside the range Incogni reports (60 for public brokers, 90 for private ones). One interval per person is what v1 needs; since the core is ours, per-category intervals (60 days for people search, as Incogni reports) can come later by letting `prepare()` read the interval per broker.

### 13. Broker insights

- **Category**: `brokerbane/data/broker_meta.json`, keyed by engine broker key, holding `category` and `evidence` (a URL on the broker's own site or an official page), reviewed by a person like the upstream `more_brokers.json`. Platforms (`app-*` keys) are category `platform` by construction. Everything else is `unknown`.
- **Disclosures**: `registry_flags.py` reads the California registry CSV (the same official file the engine fetches) for the columns on minors' data, precise geolocation and reproductive health data, keyed the way the engine keys California brokers (`ca-<id>`), cached in the database and refreshed with the broker list. Missing columns or no network leave the flags unknown.
- **Severity rule** (published in the README and the Brokers screen): high if people search, or any sensitive disclosure is yes; medium if marketing, risk and identity, financial, recruitment or health; low if platform; unknown otherwise. The reason string names the input that decided it.
- **Compliance and response time**: from the journal, across every person in the instance, exactly as the broker-insights spec defines them; median for response time.

### 14. Custom removals and reports

- **Fetcher**: built on the same rules as the core's `formcheck` page reader: httpx with no cookies, a plain user agent, GET only, 10 s timeout, 1 MB cap, at most 6 pages per site, redirects followed by hand and each hop re-checked. Before each request the host is resolved and every address checked with `ipaddress` (no private, loopback, link-local, multicast, reserved or unspecified), and the connection is pinned to the checked address so DNS rebinding cannot swap it. Tests (and only tests) may pass an explicit list of allowed test hosts to the fetcher; no setting or environment variable exposes it. Pages tried: the submitted page, then links on the same registrable domain whose text or path mentions privacy, opt-out, do not sell, contact or CCPA/GDPR. Contacts are `mailto:` links and addresses on the site's own domain; forms are those pages' URLs.
- **Filing**: confirming an email calls `fdb_add_broker` then `fdb_write_letters(match=<name>)` for the person, so the site gets the engine's letter and lifecycle. A form-only site is kept in `custom_removals` with the engine's `form_text` for the person and joins the forms list in the UI.
- **Reports**: built on the 1st from the journal for the previous month plus a bucket snapshot, stored as JSON in `reports`. The email is plain text sent with the engine's own `smtp_send`, addressed to the person's profile email only.

### 15. Testing

- Upstream's test suite is ported to `tests/core/` (imports pointed at `brokerbane.core`, environment set-up replaced by the context where needed) and runs under pytest with everything else, so a ported upstream fix brings its test with it.
- pytest suite with a temp data directory, a fake provider that replays scripted completions, and FastAPI's `TestClient`. No network: SMTP/IMAP are monkeypatched where a test needs them, and the registry download is stubbed (the engine falls back to its bundled list).
- UI: Hallmark `sloplint --scope app --render` plus a scripted browser pass over each screen's four states.

## Risks / Trade-offs

- [Small local models call tools badly] → tolerant argument parsing, tool errors fed back as text, a step limit, and the connection test that checks tool calling before saving. The README recommends a model size floor.
- [The LLM provider sees personal details] → explicit disclosure in Settings (spec llm-connections), local presets first in the list, and nothing is sent to a provider until the person configures one.
- [Autonomous mode sends mail in the person's name unattended] → off by default, a confirmation when switching it on, identity changes always need approval, and the engine never writes to the same broker twice.
- [The fork drifts from upstream and misses its fixes, such as new laws or broker list corrections] → NOTICE records the forked commit, `scripts/upstream_changes.py` lists upstream commits and the forked files they touch, each module changes as little as the product needs, and the ported tests come along with each ported fix.
- [SSE through reverse proxies (StartOS, Tor) buffering] → `Cache-Control: no-cache`, `X-Accel-Buffering: no`, a 15-second heartbeat, and the UI refetches on reconnect so it is never wrong, only late.
- [One process, in-memory run tasks] → runs survive restarts because their state is in SQLite; a run that was `running` at shutdown is marked `failed: interrupted` on start, and can be continued from chat.
- [Custom-removal fetching as a server-side request forgery vector] → address checks on every hop, pinned connections, size and page caps, GET only, and a test suite of hostile addresses (private ranges, IPv6 loopback, redirect to localhost, DNS rebinding).
- [Most brokers start as category unknown] → severity says unknown rather than guessing; the curated file grows by reviewed pull requests, and the Brokers screen links to the evidence of every category it shows.
- [Compliance figures from one household are thin] → each figure is labelled as this instance's, "not rated yet" is shown until a deadline passes, and nothing is extrapolated.
- [Household members share one operator password] → stated in Settings and the README; separate accounts are out of scope.

## Migration Plan

New project; nothing to migrate. People already using f*ck_data_brokers can copy their `~/.fuck_data_brokers` folder into `<data>/people/<id>/engine`; the README documents this. Rollback is stopping the container; each person's `state.json` keeps upstream's format, so the upstream CLI can still read it.

## Open Questions

- Image registry (GitHub Container Registry or Docker Hub) and the GitHub organisation for the public repo: decided when the repo is published; nothing in the code depends on it.
- Whether the StartOS package should generate the password and show it as a credential, or rely on first-run setup: decided in the StartOS change; both are supported here.
