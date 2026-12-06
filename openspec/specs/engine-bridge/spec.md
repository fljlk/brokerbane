# engine-bridge Specification

## Purpose

Runs brokerbane's removal core, a credited fork of f*ck_data_brokers, inside the service, and makes its state and operations available to the agent, the task runner and the dashboard without ever corrupting a person's records.

## Requirements

### Requirement: The removal core is a credited fork
The removal core SHALL be brokerbane's own code derived from gary23w/f-ck_data_brokers under its MIT licence; the repository SHALL keep the upstream copyright notice and policy, and a NOTICE file SHALL name the upstream project and the commit the fork was taken from.

#### Scenario: Attribution present
- **WHEN** the repository or an installed package is inspected
- **THEN** it contains the upstream copyright line, the upstream policy, and a NOTICE naming gary23w/f-ck_data_brokers and the forked commit

### Requirement: Each person's records live in their folder
The core SHALL keep each person's state, outbox and pages in that person's folder of the configured data directory, chosen per operation rather than from process-wide settings.

#### Scenario: Engine state lives in the data directory
- **WHEN** the service starts with data directory `/data` and acts for person `p1`
- **THEN** the core reads and writes `state.json` and its outbox under `/data/people/p1/engine` and nowhere else

#### Scenario: Two people
- **WHEN** an operation runs for person `p2` while another runs for `p1`
- **THEN** each reads and writes only its own person's folder

### Requirement: Core operations are serialised per person
The service SHALL run at most one core operation at a time for a given person, so that two callers can never interleave reads and writes of that person's state.

#### Scenario: Agent and task run at the same moment
- **WHEN** a scheduled task and an agent tool call both start an operation for the same person at the same time
- **THEN** one completes before the other begins, and both results are reflected in that person's `state.json`

### Requirement: Core operations are exposed as named tools
The service SHALL expose every core tool with its name, description and parameters, and SHALL return the tool's result or its plain-language error.

#### Scenario: Tool catalogue
- **WHEN** a client asks for the tool catalogue
- **THEN** it receives every core tool, including `fdb_status`, `fdb_write_letters`, `fdb_send` and `fdb_read_reply`, each with a JSON parameter schema

#### Scenario: Core refuses an operation
- **WHEN** a tool is called that the core rejects, such as writing letters before the profile is set
- **THEN** the call fails with the core's own message ("Tell me who you are first...") and the service keeps running

### Requirement: Mailbox password is passed, not published
The core SHALL receive the person's mailbox credential (an app password, Bridge password, SMTP token or OAuth access token) as an argument of the operation that needs it, taken from the unlocked vault. The credential SHALL NOT be written to the process environment, a file other than the secrets file, a log or a result.

#### Scenario: Sending with a stored password
- **WHEN** `fdb_send` runs for a person whose mailbox password is stored
- **THEN** the core signs in to that person's mail server with it, and the process environment never contains it

#### Scenario: Sending with an OAuth token
- **WHEN** `fdb_send` runs for a person whose Outlook.com mailbox is connected with Microsoft sign-in
- **THEN** the core signs in with XOAUTH2 using a fresh access token, and neither the token nor the refresh token appears in any log or result

#### Scenario: No password stored
- **WHEN** `fdb_send` runs and no mailbox credential is stored for the person
- **THEN** the call fails with a message pointing the person to the outbox's send-by-hand buttons

### Requirement: Read-only views of the core's state
The API SHALL provide read-only views of the profile, the status summary, requests (with broker name, state, dates and trail), a single request with its letter and answers, the letters waiting to be sent, and the broker list with search.

#### Scenario: Requests filtered by state
- **WHEN** a client asks for overdue requests
- **THEN** it receives only requests whose state is `sent`, `acknowledged` or `answered` and whose deadline has passed

#### Scenario: Letters waiting
- **WHEN** a client asks for the outbox
- **THEN** it receives each unsent letter and follow-up with its reference, broker, recipient address, subject, body and a mailto link

### Requirement: Upstream changes stay visible
The project SHALL provide a script that lists upstream commits since the forked commit and shows their changes to the forked modules, so fixes can be ported by hand.

#### Scenario: Checking for upstream fixes
- **WHEN** a maintainer runs the script
- **THEN** it prints the upstream commits after the commit named in NOTICE and the files each one changed
