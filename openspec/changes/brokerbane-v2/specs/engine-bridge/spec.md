# Spec Delta

## Purpose

The core receives whichever mailbox credential the person's provider takes, straight from the unlocked vault.

## MODIFIED Requirements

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
