# Tasks

## 1. Project setup

- [x] 1.1 Add `pyproject.toml` (Python 3.11+, fastapi, uvicorn, httpx, tzdata; dev: pytest, ruff), `brokerbane/` package skeleton, `.gitignore` (including `.claude/`), `.editorconfig`; verify `pip install -e .[dev]` succeeds and `brokerbane --help` prints
- [x] 1.2 Add MIT `LICENSE` keeping the upstream copyright line, and a README stub crediting the upstream project and stating no affiliation with any commercial service; verify both files exist and name gary23w/f-ck_data_brokers
- [x] 1.3 Add CI workflow (ruff, pytest including the ported core tests, image build) for Linux, macOS and Windows; verify by running ruff and pytest locally

## 2. Storage foundations (secret-storage, household-profiles)

- [x] 2.1 Add SQLite database with versioned migrations for every table in design decision 3; verify a fresh data dir migrates and a second start is a no-op
- [x] 2.2 Implement the secrets file (0600 where supported, per-person mailbox passwords), environment overrides (`FDB_SMTP_PASS` for the first person only) and `redact()`; verify tests for set, remove, env precedence and redaction inside an error string
- [x] 2.3 Implement people (create first person on a fresh instance, add up to 10, rename, remove with name confirmation deleting folder, rows and secret); verify tests including a confirmation mismatch that deletes nothing

## 3. engine-bridge

- [x] 3.1 Fork upstream commit a5554a1 into `brokerbane/core/` (package and data lists), add NOTICE and keep the upstream policy, and write `scripts/upstream_changes.py`; verify NOTICE names the commit and the script lists upstream commits after it
- [x] 3.2 Add a per-operation core context (person folder, mail settings, re-request interval) replacing the core's environment reads, and `EngineGateway` (per-person lock, async wrapper); verify tests that two concurrent calls both persist and that calls for two people touch only their own folders
- [x] 3.3 Pass the mailbox password through the context; verify a test that `fdb_send` signs in with the person's password (SMTP monkeypatched) and `os.environ` never holds it
- [x] 3.4 Implement the request journal (snapshot diff after each call, rebuild on start, `seen_late` for outside changes); verify tests for sent, answered and done transitions and for a change made with the engine CLI
- [x] 3.5 Implement read-only views (profile, status, requests, one request with trail, outbox with mailto links, broker search); verify tests pass
- [x] 3.6 Port upstream's tests to `tests/core/` against `brokerbane.core` and the context; verify they pass under pytest

## 4. Broker-removal core (broker-registry, deletion-requests, web-form-requests, reply-handling, follow-up-escalation)

- [x] 4.1 Acceptance tests for broker-registry through the gateway (bundled fallback without network, one entry per company, skip and undo, platforms only when named, add by hand needs email); verify they pass
- [x] 4.2 Acceptance tests for deletion-requests (minimum profile, letter contains only name, email, city, law per place, never twice, deadline per law, bounce to form or dead); verify they pass
- [x] 4.3 Acceptance tests for web-form-requests (form sheet, submitted starts deadline, ID wall with and without address); verify they pass
- [x] 4.4 Acceptance tests for reply-handling (one sample per meaning, answers queued, second refusal gives final notice, moved address only on broker domain, teach, inbox read-only with IMAP monkeypatched); verify they pass
- [x] 4.5 Acceptance tests for follow-up-escalation (reminder once, 14-day wait, complaint route after final notice, no regulator, "they say deleted"); verify they pass

## 5. removal-monitoring

- [x] 5.1 Implement per-person re-request interval (default 90, clamp 30 to 365, off) wired into the gateway's `AGAIN_DAYS`; verify a frozen-clock test that a broker deleted 91 days ago is in the next batch and is not with the cycle off
- [x] 5.2 Implement status buckets and next request dates from engine state plus journal (design decision 12 table); verify a table-driven test covering every engine state with the cycle on and off

## 6. broker-insights

- [x] 6.1 Create `brokerbane/data/broker_meta.json` with its schema and a first reviewed set of categories, each with an evidence URL; verify a test rejects entries without evidence or with an unknown category
- [x] 6.2 Implement `registry_flags.py` (California CSV disclosure columns, cached, unknown when absent); verify with a fixture CSV and with no network
- [x] 6.3 Implement the severity rule with reason strings, compliance and median response time from the journal; verify table-driven tests for each rating and the "not rated yet" case
- [x] 6.4 Add the brokers API with bucket, category, severity, compliance and name filters; verify API tests

## 7. custom-removals

- [x] 7.1 Implement the safe fetcher (address checks per hop, pinned connection, GET only, size, time and page caps); verify a hostile-address test suite (private ranges, IPv6 loopback, redirect to localhost, rebinding)
- [x] 7.2 Implement contact extraction (same-domain privacy, opt-out, contact pages; mailto and on-domain addresses; forms); verify with fixture sites
- [x] 7.3 Implement custom removal lifecycle (submit, finding contact, needs you, confirm email files a letter through the engine, form-only joins forms list) and its API; verify tests for each path

## 8. progress-reports

- [x] 8.1 Implement monthly report building from the journal and a bucket snapshot, stored per person; verify a test month with known events gives the expected figures, and a quiet month says nothing changed
- [x] 8.2 Implement report email to the person's own address only, skipped for a quiet month with nothing needing the person; verify with SMTP monkeypatched that exactly one message goes to the profile address

## 9. instance-access

- [x] 9.1 Implement password setup (env or first-run), scrypt hashing, sessions with 30-day expiry, sign-out and password change ending other sessions; verify API tests for each
- [x] 9.2 Add auth middleware (401 without session except sign-in, setup, static, `/healthz`), `X-Brokerbane` header check on non-GET calls and login throttling; verify tests for a forged POST and the sixth failed attempt

## 10. llm-connections

- [x] 10.1 Define the provider interface, internal message format and presets; verify a test lists the nine presets with kind and base URL
- [x] 10.2 Implement the OpenAI-compatible provider (tool declaration, tolerant argument parsing, error mapping); verify tests against a mocked HTTP transport
- [x] 10.3 Implement the Anthropic provider (system, tool_use/tool_result conversion, turn merging, error mapping); verify tests against a mocked HTTP transport
- [x] 10.4 Add the connection settings API, connection test and local-vs-public disclosure; verify tests for a wrong key, a localhost URL and an env-provided connection

## 11. action-approval

- [x] 11.1 Implement tool classes (engine and brokerbane tools) and the policy function; verify a table-driven test covering every class in both autonomy modes
- [x] 11.2 Implement approvals (create with human summary, approve once, decline, refuse a second decision); verify tests including the `fdb_send` summary listing brokers

## 12. agent-chat

- [x] 12.1 Write the system prompt from the engine's rules; verify a test asserts each rule is present
- [x] 12.2 Implement the agent loop as a resumable, per-person run (step limit, stop, approval pause, redacted and truncated results, interrupted runs marked failed on start); verify with a scripted fake provider: status question, setup waiting on approval, resume after restart, step limit, provider timeout keeping earlier results
- [x] 12.3 Add brokerbane tools (`bb_list_requests`, `bb_get_request`, `bb_list_brokers`, `bb_create_task`, `bb_custom_removal`, `bb_confirm_custom_contact`); verify a test for each
- [x] 12.4 Add conversation and run API (list, create, get, delete, send message, stop) and the SSE event stream with heartbeat; verify API tests including the refusal of a second message during a run

## 13. task-runner

- [x] 13.1 Implement task kinds (including `report`) mapped to engine calls and the agent, per person, with run records; verify a test per kind with the bundled list and no network
- [x] 13.2 Implement schedules (every N hours, daily, weekly, monthly, time zone), missed-run collapse, overlap skip and the scheduler loop; verify tests with a frozen clock
- [x] 13.3 Route `sends` in tasks through approvals; verify the weekly routine test in `ask` mode
- [x] 13.4 Add tasks API, the monthly report task created with each new person, and the weekly-routine offer flag; verify API tests

## 14. dashboard-ui

- [x] 14.1 Scaffold Hallmark Console tokens and base CSS (`theme.mjs scaffold console --scope app`), vendor Host Grotesk and Atkinson Hyperlegible Mono woff2 with their licences, stamp the CSS; verify no stylesheet or script references an outside host
- [x] 14.2 Build the shell: sidebar with nine destinations, person switcher and approvals badge, collapsing menu under 60rem, hash router with person and query state, `api.js`, `events.js`; verify keyboard navigation and that switching person changes the screen
- [x] 14.3 Build sign-in and first-run password screens; verify a fresh instance shows only the password screen
- [x] 14.4 Build Overview (status buckets with engine words, sent, overdue, waiting letters, next re-request, next run, latest runs, household view, profile setup lead); verify all four states render
- [x] 14.5 Build Removals table with URL filters and the request page with the trail signature, letter, answers and paste-a-reply; verify a filter survives reload and a pasted reply shows its meaning
- [x] 14.6 Build Custom removals (submit, contact found with source, confirm or edit, needs you); verify confirming a contact puts a letter in the outbox
- [x] 14.7 Build Brokers (category, severity with reason, compliance, response time, bucket, filters, skip); verify the three-filter scenario
- [x] 14.8 Build Outbox (mail-app links, copy buttons, mark sent, approval-aware send all); verify marking one sent moves it out
- [x] 14.9 Build Tasks (list, editor with schedules, run now, live runs and log); verify run-now updates without reload
- [x] 14.10 Build Agent (conversations, steps, approval cards, stop); verify an approval can be decided inline
- [x] 14.11 Build Reports (list, open a month); verify an old report shows its stored figures
- [x] 14.12 Build Settings (person profile, mailbox password, interval, report email; people; LLM presets, test and disclosure; autonomy with confirmation; time zone; password); verify secrets show only as stored
- [x] 14.13 Run `sloplint --scope app --render` on every screen and fix every FAIL; verify the report is clean, no horizontal scroll at 375px, and no third-party branding or copy

## 15. self-hosting

- [x] 15.1 Add `/healthz` (engine loaded, database writable); verify 200 normally and 503 with an unwritable data dir
- [x] 15.2 Add `brokerbane serve`, `brokerbane cli [--person ID] ...` (the core's own command line) and `brokerbane mcp [--person ID]`; verify `brokerbane cli status` reads the same data the API shows
- [x] 15.3 Add `Dockerfile` (python 3.12 slim, non-root, `/data`, 8080, healthcheck) and `compose.yaml`; verify the image builds and `/healthz` answers 200 in a running container, if Docker is available on the build machine
- [x] 15.4 Write the README (what it is, how it compares to paid removal services without naming claims we cannot check, quick start with Docker and from source, connecting a model, autonomy and approvals, household, severity rule, configuration table, data and privacy, upstream credit and policy); verify every documented command runs as written

## 16. Integration

- [x] 16.1 End-to-end pass in a browser against a running instance with a scripted fake model: set password, add a second person, set a profile through the agent with approval, refresh brokers, write letters, mark one sent, paste a reply, submit a custom removal against a local fixture site served on an allowed test host, create a weekly task, run it, build a report; verify each screen reflects each step

## Workflow follow-up

- Archive the change once the operator has reviewed the running instance.
- Next change: StartOS package (`s9pk`) built on the Docker image.
