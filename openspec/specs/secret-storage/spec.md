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
Secrets (mailbox app passwords, mailbox OAuth refresh tokens, Bridge passwords, SMTP tokens, the model API key) SHALL be stored only in the secrets file in the data directory, readable only by the service's user where the operating system supports it, and never in a person's `state.json` or the database.

#### Scenario: File permissions
- **WHEN** a secret is saved on Linux
- **THEN** the secrets file has mode 0600

### Requirement: Environment overrides
`FDB_SMTP_PASS` (for the first person only) and `BROKERBANE_LLM_API_KEY`, when set, SHALL take precedence over stored values. Settings SHALL show that such a value comes from the environment, cannot be changed there, and is kept outside the vault. When the sign-in password itself comes from `BROKERBANE_PASSWORD`, Settings SHALL warn that anyone who can read the environment can open the vault.

#### Scenario: Password from the environment
- **WHEN** `FDB_SMTP_PASS` is set
- **THEN** sending uses it, and Settings shows "set by the environment, kept outside the vault" for the mailbox password

#### Scenario: Sign-in password from the environment
- **WHEN** `BROKERBANE_PASSWORD` is set
- **THEN** Settings warns that the vault is only as safe as the environment

### Requirement: Secrets are never sent to the model
Secret values SHALL never be included in any message sent to the LLM provider.

#### Scenario: Agent asks for the mailbox password
- **WHEN** the agent asks to read the inbox
- **THEN** the tool runs with the stored password, and neither the request to the provider nor the tool result given to it contains the password

### Requirement: Secrets are encrypted at rest
Each secret SHALL be encrypted with AES-256-GCM under a random data key, with the secret's name as associated data, and the data key SHALL be stored only wrapped by a key derived from the sign-in password with scrypt.

#### Scenario: Copy of the data folder
- **WHEN** someone reads the secrets file without the sign-in password
- **THEN** it holds no secret in readable form, and no value can be decrypted from it or from the database

#### Scenario: Swapped entries
- **WHEN** the encrypted value of one secret is copied into the slot of another
- **THEN** decryption fails and the secret is treated as missing

### Requirement: The vault locks
The data key SHALL be held only in process memory, from sign-in until the vault is locked. The vault SHALL lock when the person presses "Lock now", when the last session signs out, after the chosen idle time (until restart by default, or 1, 8 or 24 hours) and on every restart.

#### Scenario: After a restart
- **WHEN** the service restarts
- **THEN** the vault is locked until someone signs in, and no secret can be read until then

#### Scenario: Lock now
- **WHEN** the person presses "Lock now"
- **THEN** the data key is dropped from memory, and the dashboard shows the vault as locked

### Requirement: Work that needs a secret waits for unlock
A task, tool call or agent step that needs a secret while the vault is locked SHALL wait as "waiting for unlock" and run once the vault is unlocked. Work that needs no secret SHALL run as usual.

#### Scenario: Scheduled send while locked
- **WHEN** a weekly send is due and the vault is locked
- **THEN** the letters are written, the sending waits, and the Tasks screen shows it as waiting for unlock

#### Scenario: Report while locked
- **WHEN** the monthly report is due and the vault is locked
- **THEN** the report is produced as usual

### Requirement: Changing the sign-in password keeps the secrets
Changing the sign-in password SHALL re-wrap the data key under the new password without losing any secret. Resetting a forgotten password SHALL discard every stored secret, and Settings SHALL say so before the password is first set.

#### Scenario: Password changed
- **WHEN** the person changes the sign-in password
- **THEN** every stored secret still works after signing in with the new password

### Requirement: Hands-off mode
A person SHALL be able to choose hands-off mode, in which no mailbox credential of theirs is stored. Sending is then only by hand, and replies arrive by paste or through a separately tracked forwarding mailbox. Settings SHALL state that hands-off mode is the only one in which a compromised server cannot reach the person's mailbox.

#### Scenario: Turning hands-off on
- **WHEN** the person turns hands-off mode on while an app password is stored
- **THEN** the app password is deleted from the vault, automatic sending is switched off for that person, and the outbox offers sending by hand

### Requirement: Credential advice
For each provider, Settings SHALL rank the credential options from safest to least safe: hands-off, then a scoped revocable OAuth token where the provider offers one, then an app password. It SHALL recommend a mailbox used only for brokerbane, and link to the README's section on protecting the mailbox.

#### Scenario: Outlook address
- **WHEN** the person's mailbox is Outlook.com
- **THEN** Settings offers hands-off or Microsoft sign-in limited to sending, and never offers a password

### Requirement: Plain secrets from v1 are migrated
At the first sign-in after upgrading, a plain-text secrets file from v1 SHALL be encrypted into the vault, and the plain file SHALL be overwritten and removed.

#### Scenario: Upgrade
- **WHEN** a v1 instance with a stored app password is upgraded and the operator signs in
- **THEN** the app password still works, and no file in the data directory holds it in plain text
