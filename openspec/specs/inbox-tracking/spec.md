# inbox-tracking Specification

## Purpose

Moves requests forward from brokers' replies without the person forwarding or pasting each one, while brokerbane sees as little of the person's mailbox as possible.

## Requirements

### Requirement: Scheduled inbox check
When inbox tracking is on for a person, the service SHALL read their mailbox on a schedule (every 6 hours by default) and handle each reply with the existing reply rules.

#### Scenario: A broker answers
- **WHEN** a broker replies "we have deleted your data" with the request's reference, from its own domain, into the tracked folder
- **THEN** within the next check the request moves to "they say deleted", without the person doing anything

#### Scenario: Vault locked
- **WHEN** the scheduled check is due and the vault is locked
- **THEN** the check waits for unlock and the Tasks screen says so

### Requirement: Only the chosen folders
The service SHALL read only the folders the person picks. The default is a folder named `brokerbane`; INBOX is added only when the person chooses it. For a Microsoft mailbox read through Graph, INBOX is the mailbox's Inbox and any other name is looked up among the top-level folders and the Inbox's subfolders, ignoring case. Reading through Graph SHALL only look: no message is marked read, moved or changed.

#### Scenario: Default folder missing
- **WHEN** inbox tracking is on with the default folder and the mailbox has no `brokerbane` folder
- **THEN** the check reads nothing and tells the person to create the folder and the filter, or to choose INBOX

#### Scenario: Outlook.com Inbox read through Graph
- **WHEN** inbox tracking reads INBOX of a connected Outlook.com mailbox
- **THEN** replies since the first letter are matched as over IMAP, and every message stays unread and in place

### Requirement: Filter guidance
Settings SHALL show, for the person's provider, a mail filter that moves broker replies into the tracked folder. The filter matches subjects containing the `[req-` reference, or senders at a domain brokerbane has written to, and Settings gives the list of those domains to copy.

#### Scenario: Gmail filter
- **WHEN** a Gmail user opens inbox tracking
- **THEN** Settings shows a Gmail search line to paste into a new filter, with the steps for applying a label

### Requirement: Reply-To sub-address
Where the provider supports sub-addressing and the person turns it on, letters sent through the mailbox SHALL carry a `Reply-To` of the person's address with `+brokerbane` added before the `@`, and the filter guidance SHALL match on it.

#### Scenario: Gmail with sub-address
- **WHEN** a Gmail user whose address is alex@example.com turns the sub-address on and a letter is sent
- **THEN** the letter's Reply-To is alex+brokerbane@example.com, and replies to it can be filtered by that address

### Requirement: A forwarding mailbox instead
A person SHALL be able to track a separate mailbox, which receives broker replies the person forwards from their personal mailbox, instead of their personal mailbox. Replies there SHALL count as theirs, matched by the request reference and the broker's domain.

#### Scenario: Reply forwarded by a filter
- **WHEN** a filter in the personal mailbox automatically forwards a broker's reply to the tracked mailbox, keeping the original sender and the reference
- **THEN** the request is updated as if the reply had arrived directly

#### Scenario: Reply forwarded by hand
- **WHEN** the person forwards a broker's reply by hand, so it arrives from the person's own address
- **THEN** the request is not changed and the message is listed for the person to confirm

### Requirement: Provider refusals are not bounces
A delivery-failure notice that carries the person's own provider's throttle signal SHALL be read as "not delivered", not as a bounce. For Outlook.com that is `OutboundSpamException`, or the bare status `5.4.0` that is all Graph's copy of that notice keeps. The broker's address stays as it is, and a request still waiting on that letter goes back to the queue with its legal clock reset.

#### Scenario: Provider refused to send
- **WHEN** a notice says Outlook.com refused to send a letter, with `OutboundSpamException` or, as read through Graph, status `5.4.0`
- **THEN** the request goes back to the queue to be sent again on the pacing, the broker's address is not marked dead, and the result links to the provider's unblock page

#### Scenario: A domain that does not exist
- **WHEN** a notice says the broker's domain does not exist (status `5.4.310`)
- **THEN** it is still a bounce: the address is dead

#### Scenario: Not delivered twice
- **WHEN** a letter that already went back to the queue once comes back undelivered again (Graph's copy of a dead-domain notice can carry the same bare `5.4.0`)
- **THEN** it is read as a bounce, so it is never resent in a loop

#### Scenario: Request moved on before the notice was read
- **WHEN** such a notice concerns a request that has since been answered or acknowledged
- **THEN** nothing changes and the result says so

### Requirement: Replies kept with their request
Each mail the inbox check matches to a request SHALL be kept, as it arrived, in the person's own data folder and listed on that request, whatever brokerbane made of it (acted on, listed for the person, or not delivered). A mail read twice is kept once.

#### Scenario: A broker answers
- **WHEN** the check matches a broker's reply to a request
- **THEN** the request's page lists the reply with its sender, subject and date

### Requirement: Reading a reply safely
The person SHALL be able to open a kept reply on its request's page. It is shown in a sandboxed frame in which no script runs and nothing is fetched from the internet, and its links open in a new tab; the links are also listed beside it. Only a mail kept for that request SHALL be shown.

#### Scenario: A broker wants a link clicked
- **WHEN** a broker's reply asks the person to confirm their request through a link
- **THEN** the person opens the reply on the request's page and follows the link in one click, in a new tab

#### Scenario: A mail with a tracking image or a script
- **WHEN** a reply carries a remote image or a script
- **THEN** the image is not fetched and the script does not run

#### Scenario: Another request's mail
- **WHEN** a mail name is asked for under a request it does not belong to
- **THEN** nothing is shown and the answer is "not found"

### Requirement: Replies through privacy-request services
A mail from a privacy-request service brokers answer through (such as OneTrust, Transcend, Ketch or Securiti) SHALL be matched to the one open request whose broker its sender name or subject names. It SHALL be acted on only when it also names the request; otherwise it is listed for the person and kept with the request, and nothing changes.

#### Scenario: Confirmation link through OneTrust
- **WHEN** a mail from an onetrust.com address, sent in a broker's name, asks the person to confirm their request and does not carry the reference
- **THEN** it is kept with that broker's request and listed for the person, who can open it and follow the link, and the request does not change

#### Scenario: The service names the request
- **WHEN** such a mail names the request's reference and says the data was deleted
- **THEN** the request moves to "they say deleted"

#### Scenario: Two brokers could match
- **WHEN** the sender name and subject name more than one broker with an open request
- **THEN** the mail is not read
