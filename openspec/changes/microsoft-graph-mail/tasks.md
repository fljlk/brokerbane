## 1. Graph mail

- [x] 1.1 `brokerbane/graph.py`: `GraphMailbox` (select, search since a day, header and full-message fetch in imaplib's shapes; folders by name; GET only) and `GraphSender` (MIME to `/me/sendMail`; Graph refusals as smtplib exceptions); `me()` for the signed-in account
- [x] 1.2 Core: a `graph` flag in the person's mail context; `outbound.smtp_session` and `inbound.imap_session` use the Graph objects when it is set
- [x] 1.3 Outlook throttle signals: `ErrorExceededMessageLimit`, `ErrorMessageSubmissionBlocked`, `TooManyRequests`, `ApplicationThrottled`, HTTP 429

## 2. Sign-in

- [x] 2.1 `oauth.py`: Graph scopes; keep the signed-in account from `GET /me`; a saved non-Graph connection becomes "sign in again" with the reason
- [x] 2.2 `mailboxes.for_core` passes the Graph flag for Microsoft mailboxes
- [x] 2.3 Connection test for Microsoft mailboxes through Graph (account for sending, Inbox for reading) with plain-word refusals
- [x] 2.4 Mailbox screen: the signed-in account, and a warning when it is not the mailbox's address

## 3. Tests and documentation

- [x] 3.1 Tests with a fake Graph: reply matching through `GraphMailbox`, read-only requests, a missing folder, sending, a dead address, throttling, scope switch, signed-in account
- [x] 3.2 Guide and README: the Graph permissions (`Mail.Read`, `Mail.Send`, `User.Read`, `offline_access`)
- [x] 3.3 Connect a real Outlook.com mailbox and run an inbox check
- [x] 3.4 Provider-block notices (`OutboundSpamException`) read as "not delivered": the letter goes back to the queue and the broker keeps its address
