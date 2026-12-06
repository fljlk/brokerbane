# Spec Delta

## Purpose

Settings and the Outbox gain the place search, the provider picker, the vault controls and the sending count.

## MODIFIED Requirements

### Requirement: Outbox screen
The Outbox SHALL list every letter waiting to be sent, with buttons to:

- open it in the person's mail app;
- copy the address, subject and body;
- mark it sent;
- send all through the mailbox when a credential is stored, following the approval rules and the sending limits.

At the top it SHALL show the count sent in the current day and week against the caps, any pause in force and when the next letter may go.

#### Scenario: Sending by hand
- **WHEN** the person opens a letter in their mail app, sends it, and presses "Mark sent"
- **THEN** the request moves to In progress with its deadline, leaves the outbox, and today's count goes up by one

### Requirement: Settings screen
The Settings screen SHALL edit, for the current person, the profile (with the place search), the mailbox (provider, sign-in, test), hands-off mode, sending limits, inbox tracking, re-request interval and report email; and, for the instance, the people, the vault, the LLM connection (presets, sign-in, model list, test, data disclosure), autonomy, time zone, online place lookup and sign-in password.

#### Scenario: Stored secret
- **WHEN** a mailbox password is stored
- **THEN** Settings shows that one is stored and offers replace and remove, and never shows its value

#### Scenario: Vault locked
- **WHEN** the vault is locked
- **THEN** every screen shows a "Vault locked" notice with an unlock action, and Settings shows each secret as stored but locked
