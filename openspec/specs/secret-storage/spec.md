# secret-storage Specification

## Purpose

Lets an unattended instance send, read the inbox and call a model, which needs a mailbox app password and an LLM key, while making those secrets as hard to leak as a single-user server allows.

## Requirements

### Requirement: Secrets are write-only through the API
The LLM API key and each person's mailbox app password SHALL be settable and removable through the API, and no API response, log line, task result or conversation SHALL contain their values.

#### Scenario: Reading settings
- **WHEN** a client reads the settings while both secrets are stored
- **THEN** the response says each is stored and holds neither value

#### Scenario: Engine error quoting a password
- **WHEN** an engine or provider error message contains a stored secret
- **THEN** the secret is replaced by `[hidden]` before the message is stored or shown

### Requirement: Secrets stay in the data directory
Secrets SHALL be stored in one file in the data directory, readable only by the service's user where the operating system supports it, and never in a person's `state.json` or the database.

#### Scenario: File permissions
- **WHEN** a secret is saved on Linux
- **THEN** the secrets file has mode 0600

### Requirement: Environment overrides
`FDB_SMTP_PASS` (for the first person only) and `BROKERBANE_LLM_API_KEY`, when set, SHALL take precedence over stored values, and the settings SHALL show that a value comes from the environment and cannot be changed there.

#### Scenario: Password from the environment
- **WHEN** `FDB_SMTP_PASS` is set
- **THEN** sending uses it, and Settings shows "set by the environment" for the mailbox password

### Requirement: Secrets are never sent to the model
Secret values SHALL never be included in any message sent to the LLM provider.

#### Scenario: Agent asks for the mailbox password
- **WHEN** the agent asks to read the inbox
- **THEN** the tool runs with the stored password, and neither the request to the provider nor the tool result given to it contains the password
