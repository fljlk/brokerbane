# Spec Delta

## Purpose

Sending through the mailbox works with whatever credential the person's provider takes, and always within the sending limits.

## MODIFIED Requirements

### Requirement: Two ways to send
A letter SHALL be sendable either through the person's own mailbox, with the credential their provider takes (an app password, a Microsoft sign-in, a Proton Bridge password or an SMTP token), or by the person from their own mail app, after which they mark it sent. Both ways SHALL keep to the mailbox's sending limits.

#### Scenario: Bounce while sending
- **WHEN** the mail server refuses a broker's address as unknown
- **THEN** the request moves to the broker's web form if it has one, otherwise it is marked as a dead address, and the other letters still go

#### Scenario: Outlook.com through Microsoft sign-in
- **WHEN** an Outlook.com mailbox is connected with Microsoft sign-in and a send is approved
- **THEN** the letters are sent through Outlook's SMTP server with the OAuth token, within the mailbox's caps
