# mailbox-connections Specification

## Purpose

Lets each person connect the mailbox they already use: the common providers are known in advance, with the right sign-in method, servers and help, and anything else can be found or typed.

## Requirements

### Requirement: Provider catalogue
The service SHALL recognise these providers from the person's email domain:

- Gmail;
- Outlook.com, Hotmail and Live;
- Yahoo;
- AOL;
- iCloud;
- GMX and web.de;
- Proton;
- Tuta.

For each one it SHALL know the sign-in method, the sending and reading servers, the default sending limits, and step-by-step help that links to the provider's own pages.

#### Scenario: Gmail address
- **WHEN** a person's email is at gmail.com
- **THEN** Settings shows Gmail, asks for an app password, and links to Google's app-password page, noting that 2-Step Verification must be on first

#### Scenario: iCloud address
- **WHEN** a person's email is at icloud.com
- **THEN** Settings shows iCloud, asks for an app-specific password, and fills in `smtp.mail.me.com` and `imap.mail.me.com`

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

### Requirement: Proton through Bridge or a token
For Proton addresses, the service SHALL connect through a Proton Mail Bridge the person runs, given its host, ports and Bridge password, pinning Bridge's certificate on first use. Where the person has a paid plan with a custom domain, it SHALL connect to Proton's SMTP server with an SMTP token. For free Proton accounts, it SHALL offer sending by hand only.

#### Scenario: Bridge certificate changes
- **WHEN** the Bridge presents a different certificate from the one pinned
- **THEN** sending stops and Settings asks the person to confirm the new fingerprint

### Requirement: Tuta is by hand
For Tuta addresses, the service SHALL explain that Tuta offers no IMAP, SMTP or bridge, and SHALL offer sending by hand and pasting or forwarding replies.

#### Scenario: Tuta address
- **WHEN** a person's email is at tuta.com
- **THEN** Settings shows no password field, says why, and the outbox offers only sending by hand

### Requirement: Unknown providers
For a domain the catalogue does not know, the person SHALL be able to look up its servers in Thunderbird's public provider database, and then the domain's own autoconfig address. Only the domain SHALL be sent, and only when the person asks. Otherwise the person types the servers.

#### Scenario: Looking up a provider
- **WHEN** the person's email is at an unknown domain and they press "Find the servers"
- **THEN** the service sends only that domain to the provider database and fills in the servers it returns, for the person to confirm

### Requirement: Connection test
The person SHALL be able to test a mailbox before relying on it. The test signs in to the sending server, and to the reading server when inbox tracking is on or reading was granted, sends nothing, reads no message, and reports success or the provider's refusal in plain words. For a Microsoft mailbox, it asks Graph for the signed-in account, and for the Inbox when reading is tested.

#### Scenario: Wrong app password
- **WHEN** the test signs in with an app password the provider refuses
- **THEN** the result says the provider refused the password, links to that provider's app-password help, and the password is not shown

#### Scenario: Reading permission missing
- **WHEN** a Microsoft mailbox is tested for reading and Graph refuses access to the Inbox
- **THEN** the result says reading was not approved and asks the person to connect again with reading replies ticked
