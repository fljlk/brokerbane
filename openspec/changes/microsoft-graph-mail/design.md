## Context

The core sends through `outbound.smtp_session` (an `smtplib` server) and reads through `inbound.imap_session` (an
`imaplib` mailbox). The reply matching in `inbound.inbox` uses five mailbox operations: `select` read-only, `search`
since a day, `fetch` of three header fields with the arrival time, and `fetch` of the whole message. Sending uses
`send_message`, and the pacing in `sender.py` reads `smtplib` exceptions to tell a dead address from a "slow down".

## Goals / Non-Goals

**Goals:**
- Outlook.com mailboxes read and send without IMAP or SMTP.
- No change to matching, bounces, pacing or the read-only rule.
- One Microsoft sign-in for both.

**Non-Goals:**
- Graph for other providers (Gmail and the rest keep app passwords over IMAP and SMTP).
- A forwarding mailbox on Outlook.com read through Graph: a forwarding mailbox keeps its own provider's method.
- Microsoft 365 work accounts (the sign-in stays on the personal-accounts endpoint).

## Decisions

### Wrap Graph in the shapes the core already uses

`graph.GraphMailbox` answers `select`, `search` and `fetch` the way `imaplib` does, from Graph's message list
(`receivedDateTime`, `from`, `subject`, `internetMessageId`) and each message's MIME source (`/messages/{id}/$value`).
`graph.GraphSender` answers `send_message` by posting the MIME message, base64-encoded, to `/me/sendMail`, and raises
`smtplib` exceptions for Graph's refusals: an unknown recipient becomes `SMTPRecipientsRefused`, a token refusal
`SMTPAuthenticationError`, throttling and blocking `SMTPDataError` carrying Graph's error code. The core picks them
when the person's context says the mailbox uses Graph.

The alternative was a second reading path in the core. It would duplicate the matching that the tests already cover.

Graph reading stays read-only: only GET requests, and `$value` does not mark a message read.

### Send the letter as MIME

Posting the same MIME message the SMTP path builds keeps the Date, Message-ID and Reply-To headers, and the text
exactly as written. Graph saves a copy in Sent Items, as Outlook does.

### Folders by name

INBOX maps to Graph's well-known `inbox`. Another name is looked up among the top-level folders and the Inbox's
subfolders, case-insensitively. A missing folder is reported as before, never created.

### Scopes and the switch

Scopes: `https://graph.microsoft.com/Mail.Send`, `https://graph.microsoft.com/User.Read`, `offline_access`, plus
`https://graph.microsoft.com/Mail.Read` when reading is on. A saved connection whose scope is not Graph's is set to
"sign in again" with an explanation, because a refresh token cannot be turned into a Graph token without the person's
consent.

After the token arrives, `GET /me` gives the signed-in account (`mail`, else `userPrincipalName`). It is kept with the
connection and shown in Settings, with a warning when it differs from the mailbox address.

### Throttle signals

Graph's `ErrorExceededMessageLimit`, `ErrorMessageSubmissionBlocked`, `TooManyRequests`, `ApplicationThrottled` and
HTTP 429 join Outlook's throttle signals, so the 48-hour pause applies as before. `ErrorSendAsDenied` is left out on
purpose: it means the account may not send as that address, which waiting does not fix.

## Risks / Trade-offs

- **Graph can refuse a consumer mailbox** (`MailboxNotEnabledForRESTAPI`) → the connection test says so in plain words.
- **One more host to reach** (graph.microsoft.com) → the same timeout and error handling as the token endpoint.
- **Large inboxes** → the list is paged 200 at a time with `$select`, from the day before the first letter only.
