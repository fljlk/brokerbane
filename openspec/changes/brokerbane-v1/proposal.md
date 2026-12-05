# Proposal

## Why

Commercial data-removal services such as Incogni charge a subscription to do one job: ask hundreds of data brokers to delete you, keep asking because they re-list you, and show you where each broker stands. f*ck_data_brokers already does the hard, legal part for free, but only from a terminal menu or an MCP client, and nobody remembers to run it every week. brokerbane is the first release of a self-hosted, open-source broker remover: the engine's letters and reply handling, the features people expect from a paid service, an agent that does the work for you, and a dashboard, running on your own server (StartOS first).

## What Changes

The broker-removal core, forked from f*ck_data_brokers and specified here because the project now owns it:

- Fork upstream's package (code, tests, broker lists) into `brokerbane/core/` under its MIT licence, credited in a NOTICE file that names the forked commit, keeping its `policy.md`; adapt it to take each person's folder, mailbox password and re-request interval per operation instead of from environment variables; a script lists upstream changes since the fork so fixes can be ported.
- Broker list from official registries; deletion letters that quote the person's law and give away only name, email and city; web-form sheets; reply classification and answers; reminders, final notices and complaint routes.

What a paid removal service offers, done locally:

- **Monitoring**: re-request brokers on a cycle (90 days by default) because they buy the data again, with plain status buckets (Not started, In progress, Needs you, Monitoring, Completed).
- **Broker overview**: category, severity with its reason, and compliance and response times computed from this instance's own history, with filters.
- **Custom removals**: submit any page showing your data; brokerbane finds the site's privacy contact on its own pages and files the request.
- **Household**: up to 10 people per instance, each with their own profile, mailbox, requests and history.
- **Monthly reports**: in the dashboard, and optionally emailed to the person's own address.

What makes it agentic and self-hosted:

- A Python web service that owns the core (one operation at a time per person, one folder per person) and keeps its own records in one data directory.
- An agent that uses the core's tools, follows its rules (never invent details, never send ID, never click broker links), and asks before anything leaves the machine unless autonomy is switched on.
- LLM connections through standard APIs: any OpenAI-compatible endpoint (OpenAI, OpenRouter, Groq, Together, Mistral, Ollama, LM Studio, vLLM, llama.cpp) and the Anthropic Messages API, with presets, a connection test and a statement of what the provider will see.
- A task runner for one-off and scheduled jobs with run history.
- A dashboard whose screens follow the structure people know from removal services (overview, removals, custom removals, brokers) plus outbox, tasks, agent, reports and settings, in brokerbane's own Hallmark-based design.
- Single sign-in, write-only secrets, and one Docker image configured by environment variables with a health check.

Out of scope for this change:

- The StartOS package itself: a follow-up change built on this Docker image.
- An exposure scanner that searches people-search sites for the person: it would hand their details to the very sites they want to leave, and runs into CAPTCHAs and terms of use.
- Compliance or response figures pooled across instances: they need a central server, which a self-hosted privacy tool should not depend on.
- Reproducing another product's look: logos, illustrations, colours and copy are brokerbane's own.
- Separate sign-in accounts per household member: the household shares one operator password.
- Filling in brokers' web forms with a browser, token-by-token streaming of model output, remote MCP for outside agents, and translations.

## Capabilities

### New Capabilities

Broker-removal core (forked from f*ck_data_brokers):

- `broker-registry`: where the broker list comes from and how the person chooses who is written to.
- `deletion-requests`: the minimum profile, the letters, the law they quote, deadlines and sending.
- `web-form-requests`: form sheets for brokers without email, and requests that hit an ID wall.
- `reply-handling`: classifying replies, writing answers, never following links, reading the inbox read-only.
- `follow-up-escalation`: reminders, final notices, complaint routes and honest outcome wording.

Removal-service features:

- `removal-monitoring`: the re-request cycle and status buckets.
- `broker-insights`: category, severity, compliance, response times and filters.
- `custom-removals`: removals for sites on no registry, from a submitted page.
- `household-profiles`: several people per instance, kept apart.
- `progress-reports`: monthly reports in the dashboard and by email to the person.

Agent, dashboard and hosting:

- `engine-bridge`: the credited fork, run per person, and its state and operations exposed to the service.
- `llm-connections`: configuring, testing and using a language model.
- `agent-chat`: conversations with the agent, its tool use and its rules.
- `action-approval`: which actions need approval, autonomy, and deciding approvals.
- `task-runner`: one-off and scheduled tasks, runs and logs.
- `dashboard-ui`: the web screens.
- `instance-access`: signing in and protecting the API.
- `secret-storage`: storing the LLM key and mailbox passwords without returning them.
- `self-hosting`: the container image, configuration, data directory and health check.

### Modified Capabilities

None (the project has no specs yet).

## Impact

- New code: `brokerbane/` (Python service), `brokerbane/core/` (the forked removal core), `web/` (static dashboard, no build step), `brokerbane/data/broker_meta.json` (reviewed broker categories with evidence), `tests/`, `Dockerfile`, `compose.yaml`, `scripts/`.
- New runtime dependencies: FastAPI, Uvicorn, httpx (Python 3.11+). The core stays standard-library only.
- Outbound network: the broker registries, each person's own mail server, the LLM endpoint the operator configures, and the pages of sites the person submits for custom removal. Nothing else.
- Data: one directory holding a folder per person (engine `state.json` and outbox) plus brokerbane's SQLite database and secrets file.
- Licence and attribution: MIT, keeping the upstream copyright notice and `policy.md`; NOTICE and the README credit the upstream project and name the forked commit. No affiliation with any commercial service is claimed or implied.
