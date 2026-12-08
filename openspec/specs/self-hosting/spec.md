# self-hosting Specification

## Purpose

Makes brokerbane one container that anyone can run on a home server, and that a StartOS package can wrap without changes: one port, one data directory, configuration by environment.

## Requirements

### Requirement: One container image
The project SHALL build one container image for linux/amd64 and linux/arm64 that runs the service as a non-root user, listens on one HTTP port (8080 by default, `BROKERBANE_PORT`) and keeps all state in one volume (`/data` by default, `BROKERBANE_DATA`).

#### Scenario: Start with a volume
- **WHEN** the image runs with a volume mounted at `/data`
- **THEN** the dashboard answers on port 8080, and stopping, removing and recreating the container keeps every request, task, conversation and setting

### Requirement: Configuration by environment
The service SHALL read its configuration from environment variables: data directory, port, password, time zone, LLM kind, base URL, model and key, and the engine's own `FDB_SMTP_*` and `FDB_IMAP_HOST` variables; values set in the environment SHALL take precedence over values saved in Settings.

#### Scenario: Model from the environment
- **WHEN** `BROKERBANE_LLM_KIND=openai`, `BROKERBANE_LLM_BASE_URL` and `BROKERBANE_LLM_MODEL` are set
- **THEN** the agent uses that connection and Settings shows it as set by the environment

### Requirement: Health check
The service SHALL answer `GET /healthz` without a session with status 200 and a body saying whether the engine loaded and the database is writable, and with 503 when either is not.

#### Scenario: Healthy
- **WHEN** the service is running normally
- **THEN** `/healthz` answers 200 with `{"engine": "ok", "database": "ok"}`

### Requirement: Runs from source
The service SHALL also run from a checkout with Python 3.11 or newer on Linux, macOS and Windows with one install command and one start command, documented in the README.

#### Scenario: Developer start
- **WHEN** a developer installs the package and runs `brokerbane serve`
- **THEN** the dashboard opens on `http://localhost:8080` with data in `~/.brokerbane`

### Requirement: Core CLI and MCP still available
The image SHALL include the core's own command line and stdio MCP server, run for a chosen person against the same data directory.

#### Scenario: Status from the container
- **WHEN** an operator runs `brokerbane cli status` inside the container
- **THEN** it prints the status of the same `state.json` the dashboard shows

### Requirement: A stop does not wait on open dashboards
When the service is stopped, it SHALL wait at most a few seconds for open connections, including a dashboard's live updates stream, before closing them and exiting.

#### Scenario: Stop with a dashboard open
- **WHEN** the service is stopped while a dashboard tab is open
- **THEN** it exits within a few seconds instead of waiting until the service manager kills it
