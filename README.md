# brokerbane

**Self-hosted data broker removal, with an agent that does the asking.**

brokerbane writes legal deletion and opt-out letters to hundreds of registered data brokers in your name, sends
them from your own mailbox when you say so, reads what brokers write back, chases the ones that go quiet, and asks
again on a cycle because brokers buy the same data back. You follow all of it on a dashboard, hand the routine work
to an agent driven by the language model you choose, and let scheduled tasks keep it going. It runs on your own
server, and your details stay there.

brokerbane is built on [f\*ck_data_brokers](https://github.com/gary23w/f-ck_data_brokers), the free tool that writes the
letters, knows the laws and reads the replies. It is an independent open-source project, not affiliated with,
endorsed by or connected to any commercial data-removal service.

> **By using brokerbane you accept the [policy](POLICY.md)** (from f\*ck_data_brokers): you send the letters, in your
> own name, and you are responsible for them. It is not legal advice.

## What it does

| | |
|---|---|
| **Removal letters** | Brokers from the official California, Oregon and Texas registries, reviewed reports, and platforms you name. Each letter quotes the law where you live and gives the broker your name, email and city, never a street address, a birthday or an ID. |
| **Replies** | Paste a reply, or let it read your inbox (read-only). It tells you what the broker means, writes your answer to an ID demand or a refusal, never clicks their links, and only believes a "write to us here" address on the broker's own domain. |
| **Chasing** | A reminder after the legal deadline, a final notice after a second refusal, then the regulator for your law and what to send them. |
| **Monitoring** | A broker that says it deleted you is asked again after 90 days (30 to 365, or off). Every broker sits in one status: Not started, In progress, Needs you, Monitoring or Completed. |
| **Broker overview** | Category and severity with the reason shown, plus each broker's compliance and response time, computed from your own requests. Nothing is guessed: no source means "unknown". |
| **Custom removals** | Paste a page on any site that shows you. brokerbane reads that site's own pages for a privacy contact, shows you what it found, and files the request once you confirm. |
| **Household** | Up to 10 people per instance, each with their own details, mailbox, requests and history. Letters always go out in that person's own name. |
| **Monthly reports** | What was done and what still needs you, in the dashboard and, if you like, by email to yourself. |
| **Agent** | Chat with an agent that uses the same tools, shows each step, and asks you before anything leaves the server. |
| **Tasks** | The routine, letters, sending, inbox, chasing, reports or a written instruction for the agent, run now or on a schedule. |

**What it never does:** send your ID, street address or birthday; click a broker's link; get past a CAPTCHA for
you; write to a broker twice for the same request; or call something deleted because a letter went out. A broker
saying "deleted" is shown as "they say deleted".

## Quick start with Docker

```sh
docker compose up -d
```

Open <http://localhost:8080> and choose a password. Then:

1. **Settings**: who the letters are from (full legal name, email, where you live).
2. **Brokers**: refresh the list from the registries.
3. **Outbox**: write the first letters. Send each one from your mail app, or add your mailbox app password in Settings to send from brokerbane.
4. **Overview**: accept the weekly routine, and come back when brokers answer.

Without compose:

```sh
docker build -t brokerbane .
docker run -d -p 8080:8080 -v brokerbane-data:/data brokerbane
```

## From source

Python 3.11 or newer, on Linux, macOS or Windows:

```sh
python -m venv .venv
. .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
brokerbane serve
```

The dashboard opens on <http://localhost:8080>, with your data in `~/.brokerbane`.

## Connecting a language model

The agent needs a model that can call tools. Choose one in **Settings, Language model**, or set it in the environment.
Use the test button before you save.

| Kind | Works with | Address |
|---|---|---|
| OpenAI-compatible | Ollama, LM Studio, vLLM, llama.cpp server, OpenAI, OpenRouter, Groq, Mistral, Together | for example `http://localhost:11434/v1` |
| Anthropic | the Anthropic Messages API | `https://api.anthropic.com` |

**What the model sees:** your name, email addresses, city, where you live, the brokers' names and the text of replies the
agent reads. Never your passwords. A local model (Ollama, LM Studio) keeps all of that on your network; a hosted one
receives it. Settings says which applies to your choice. Small local models call tools less reliably; models from
about 14 billion parameters upward do much better.

No model? Everything except the chat works without one: the dashboard, the tasks and the reports.

To try the agent without any model, `python scripts/fake_llm.py` starts a scripted stand-in on
`http://127.0.0.1:11500/v1` that answers a few plain requests with the matching tool.

## Approvals and autonomy

| Action | Ask me first (default) | Autonomous |
|---|---|---|
| Sending letters (`fdb_send`) | waits for your approval | runs |
| Recording on your behalf (marking sent, an ID wall, saving a task, confirming a custom contact) | waits | runs |
| Changing who the letters are from (`fdb_setup`) | waits | **still waits** |
| Everything else (reading, writing drafts, reading replies) | runs | runs |

Approvals appear in the chat and on the Agent screen. Each one runs exactly once, with the arguments shown, and they
survive a restart. Scheduled tasks follow the same rules: a weekly send in "ask" mode writes the letters and waits for you.

## Configuration

Environment variables take precedence over Settings. A value set here shows as "set by the environment" in the dashboard.

| Variable | Default | What it does |
|---|---|---|
| `BROKERBANE_DATA` | `~/.brokerbane` (`/data` in the image) | where everything is kept |
| `BROKERBANE_HOST`, `BROKERBANE_PORT` | `127.0.0.1`, `8080` (`0.0.0.0` in the image) | where the dashboard listens |
| `BROKERBANE_PASSWORD` | none: chosen on first visit | the sign-in password; it cannot then be changed from the dashboard |
| `BROKERBANE_TZ` | `UTC` | the time zone schedules run in |
| `BROKERBANE_LLM_KIND` | | `openai` or `anthropic` |
| `BROKERBANE_LLM_BASE_URL`, `BROKERBANE_LLM_MODEL`, `BROKERBANE_LLM_API_KEY` | | the model connection |
| `BROKERBANE_LLM_TIMEOUT` | `120` | seconds to wait for the model |
| `BROKERBANE_AGENT_STEPS` | `24` | the most steps one agent run may take |
| `FDB_SMTP_PASS` | | mailbox app password for the first person |
| `FDB_SMTP_HOST`, `FDB_SMTP_PORT`, `FDB_SMTP_USER`, `FDB_SMTP_SSL`, `FDB_IMAP_HOST` | known for Gmail, Outlook, Yahoo, iCloud | mail servers for other providers (first person) |
| `BROKERBANE_TRUSTED_PROXIES` | `127.0.0.1` | proxies whose forwarded headers are trusted |

## Where your data lives

Everything is in the data folder: one folder per person (`people/<id>/engine/state.json` and the outbox, in the same
format as f\*ck_data_brokers), `brokerbane.db` (conversations, tasks, approvals, the history of each request) and
`secrets.json` (the password hash, mailbox app passwords, the model key; readable only by the service). Nothing is
uploaded anywhere except the letters you send and the prompts to the model you chose. Back up the folder; delete it
and everything is gone.

Already using f\*ck_data_brokers? Copy your `~/.fuck_data_brokers` folder into `people/<id>/engine` (find the id with
`brokerbane people`) before starting brokerbane.

## Severity, categories and compliance

- **Category** comes only from [`brokerbane/data/broker_meta.json`](brokerbane/data/broker_meta.json), where every entry links to its evidence on the company's own site. Add one with a pull request.
- **Severity**: high for a people-search site, or when California's registry says the broker collects sensitive data (minors, precise geolocation, biometrics, reproductive health and the like); medium for marketing, risk and identity, financial, recruitment or health brokers, or when the registry says it sold data to a foreign actor, governments, law enforcement or an AI developer; low for a platform; unknown otherwise.
- **Compliance**: compliant when every answer came within the legal deadline; inconsistent when one came late or only after a reminder; resistant after a refusal, an ID wall or silence after a reminder; not rated yet until a deadline has passed. Response time is the median from sending to the final answer. Both count only this instance's requests.

## Command line

```sh
brokerbane serve                      # the dashboard, the agent and the task runner
brokerbane people                     # who is in this instance, with their ids
brokerbane cli --person <id> status   # the removal core's own commands, for one person
brokerbane mcp --person <id>          # the core's MCP server, for an outside AI client
```

Inside the container: `docker exec <container> brokerbane cli status`.

## Development

```sh
pip install -e ".[dev]"
python -m pytest
python -m ruff check brokerbane tests scripts
python scripts/upstream_changes.py    # what f*ck_data_brokers changed since the fork
```

The project is planned with [OpenSpec](https://github.com/Fission-AI/OpenSpec): the specifications live in `openspec/`.
The dashboard is plain HTML, CSS and JavaScript modules with no build step, designed with the
[Hallmark](https://github.com/nutlope/hallmark) design skill (Console theme).

## Credit

The removal core in `brokerbane/core/` is a fork of [gary23w/f-ck_data_brokers](https://github.com/gary23w/f-ck_data_brokers)
(MIT). The letters, the laws they quote, the reply rules and the broker lists are its work; see [NOTICE](NOTICE) for the
forked commit and what brokerbane changed. Fonts: Host Grotesk and Atkinson Hyperlegible Mono (SIL Open Font License).

## Licence

MIT. See [LICENSE](LICENSE). The broker list is a public record published by the State of California (with the Oregon
and Texas registries) and is not covered by this licence.
