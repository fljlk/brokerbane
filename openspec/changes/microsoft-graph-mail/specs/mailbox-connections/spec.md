# Spec Delta

## Purpose

Outlook.com mailboxes send and read through Microsoft Graph, so they work even where Microsoft refuses IMAP or SMTP to a signed-in app.

## MODIFIED Requirements

### Requirement: Microsoft sign-in for Outlook.com
For Outlook.com, Hotmail and Live mailboxes, the service SHALL sign in with Microsoft's OAuth2 device code flow and SHALL send and read through Microsoft Graph with the resulting token. It asks for `Mail.Send`, `User.Read` and `offline_access`, and `Mail.Read` only when reading replies is on. It SHALL never ask for a password for these mailboxes. After sign-in it SHALL show the account that signed in, and warn when that is not the mailbox's address.

#### Scenario: Connecting Outlook
- **WHEN** the person chooses to connect an outlook.com mailbox
- **THEN** Settings shows a code and Microsoft's sign-in address, and once the person approves on any device the mailbox shows as connected, with the signed-in account and no password asked

#### Scenario: Signed in with another account
- **WHEN** the account that approved is not the mailbox's address
- **THEN** Settings names both and says letters would go out from the signed-in account

#### Scenario: Connected before the switch to Graph
- **WHEN** a mailbox was connected with the earlier SMTP and IMAP permissions
- **THEN** it shows "sign in again" with the reason, and automatic sending for it pauses until the person reconnects

#### Scenario: Token expired for good
- **WHEN** Microsoft refuses to renew the token
- **THEN** the mailbox shows "sign in again", automatic sending for it pauses, and a Needs-you item asks the person to reconnect

#### Scenario: SMTP turned off by Microsoft
- **WHEN** Microsoft has switched authenticated SMTP off for the mailbox
- **THEN** letters still go out, through Graph, and nothing asks the person to send by hand for that reason

#### Scenario: Microsoft says slow down
- **WHEN** Graph refuses a letter as over the sending limit, blocked, or with HTTP 429
- **THEN** the letter waits and automatic sending pauses as for any provider's throttle signal

#### Scenario: No client ID
- **WHEN** neither the image nor `BROKERBANE_MS_CLIENT_ID` provides a Microsoft client ID
- **THEN** Settings explains how to register one, and the rest of brokerbane keeps working

### Requirement: Connection test
The person SHALL be able to test a mailbox before relying on it. The test signs in to the sending server, and to the reading server when inbox tracking is on or reading was granted, sends nothing, reads no message, and reports success or the provider's refusal in plain words. For a Microsoft mailbox, it asks Graph for the signed-in account, and for the Inbox when reading is tested.

#### Scenario: Wrong app password
- **WHEN** the test signs in with an app password the provider refuses
- **THEN** the result says the provider refused the password, links to that provider's app-password help, and the password is not shown

#### Scenario: Reading permission missing
- **WHEN** a Microsoft mailbox is tested for reading and Graph refuses access to the Inbox
- **THEN** the result says reading was not approved and asks the person to connect again with reading replies ticked
