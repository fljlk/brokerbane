# Spec Delta

## Purpose

Reading replies from an Outlook.com mailbox goes through Microsoft Graph, with the same folder and read-only rules as IMAP, and a notice that the person's own provider refused to send is not taken for a dead broker address.

## MODIFIED Requirements

### Requirement: Only the chosen folders
The service SHALL read only the folders the person picks. The default is a folder named `brokerbane`; INBOX is added only when the person chooses it. For a Microsoft mailbox read through Graph, INBOX is the mailbox's Inbox and any other name is looked up among the top-level folders and the Inbox's subfolders, ignoring case. Reading through Graph SHALL only look: no message is marked read, moved or changed.

#### Scenario: Default folder missing
- **WHEN** inbox tracking is on with the default folder and the mailbox has no `brokerbane` folder
- **THEN** the check reads nothing and tells the person to create the folder and the filter, or to choose INBOX

#### Scenario: Outlook.com Inbox read through Graph
- **WHEN** inbox tracking reads INBOX of a connected Outlook.com mailbox
- **THEN** replies since the first letter are matched as over IMAP, and every message stays unread and in place

## ADDED Requirements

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
