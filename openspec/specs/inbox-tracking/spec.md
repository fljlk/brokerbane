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
The service SHALL read only the folders the person picks. The default is a folder named `brokerbane`; INBOX is added only when the person chooses it.

#### Scenario: Default folder missing
- **WHEN** inbox tracking is on with the default folder and the mailbox has no `brokerbane` folder
- **THEN** the check reads nothing and tells the person to create the folder and the filter, or to choose INBOX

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
