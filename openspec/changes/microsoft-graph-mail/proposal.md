## Why

Reading an Outlook.com mailbox over IMAP with a Microsoft token fails for some personal accounts. Microsoft accepts the
token, then answers "User is authenticated but not connected" every time, even with IMAP switched on. It is a known
problem on Microsoft's side since late 2024, with no fix announced. Microsoft Graph, its web interface for mail, does
not have it. Graph also offers a read-only mail permission (`Mail.Read`), where IMAP's permission allows changing and
deleting mail, and it is not affected by Microsoft switching authenticated SMTP off on newer mailboxes.

A Microsoft token is issued for one service at a time, so sending stays with reading: one sign-in, one token, one
approval.

## What Changes

- Outlook.com, Hotmail and Live mailboxes send and read through Microsoft Graph instead of SMTP and IMAP. The Microsoft
  sign-in asks for `Mail.Send`, `User.Read`, `offline_access`, and `Mail.Read` when reading replies is on.
- The reply matching, bounce handling, folder choice, read-only rule, pacing and throttle back-off are unchanged:
  Graph is wrapped so the core sees the same mailbox and sending operations as before.
- After sign-in, brokerbane asks Graph which account signed in and shows it. If it is not the mailbox's address,
  Settings says so.
- A mailbox connected with the earlier SMTP and IMAP permissions is asked to connect again once.
- The connection test checks Graph: the account for sending, the Inbox for reading.
- Other providers keep SMTP and IMAP.
- The Microsoft sign-in guide lists the new permissions.

## Capabilities

### Modified Capabilities

- `mailbox-connections`: the Microsoft sign-in uses Graph for sending and reading, shows the signed-in account, and
  asks once for a new sign-in after the switch; the connection test checks Graph for these mailboxes.
- `inbox-tracking`: reading the chosen folders through Graph for Microsoft mailboxes, with the same read-only rule.

## Impact

- New `brokerbane/graph.py`; changes in `brokerbane/oauth.py`, `brokerbane/mailboxes.py`, `brokerbane/mailtest.py`,
  `brokerbane/core/outbound.py`, `brokerbane/core/inbound.py`, `brokerbane/core/context.py`, the Outlook entry of
  `brokerbane/data/mail_providers.json` and the mailbox screen.
- Operators add `Mail.Read`, `Mail.Send` and `User.Read` (Microsoft Graph, delegated) to their app registration.
- No new dependency: Graph is called with httpx.
