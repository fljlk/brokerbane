# reply-handling Specification

## Purpose

Turns a broker's reply into a decision: what it means, what state the request is in now, and the answer to send, without ever following a broker's link or giving them more data.

## Requirements

### Requirement: Replies are classified
A reply SHALL be classified as one of: done, no record, click link, wants ID, use form, wants details, refused, received, bounced, moved or unclear, ignoring the text of our own letter quoted in it.

#### Scenario: Automatic acknowledgement
- **WHEN** a reply says "We have received your request and will respond within 45 days"
- **THEN** it is classified as received and the request's deadline keeps running

### Requirement: Answers are written for excuses
For wants ID, wants details and refused, an answer SHALL be written and queued in the outbox; a second refusal SHALL produce a final notice with seven days to act instead.

#### Scenario: Demand for more details
- **WHEN** a broker asks for date of birth and home address
- **THEN** an answer declining to give more details is queued and the request is marked answered

### Requirement: Links are never followed
brokerbane SHALL never open a link from a broker's reply; for click link it SHALL tell the person to check where the link goes and click it themselves only if it is on the broker's own site.

#### Scenario: Verification link
- **WHEN** a reply asks the person to click a link to verify their email
- **THEN** no link is opened and the person is told how to check it

### Requirement: Moved addresses only on the broker's domain
When a reply says to write to another address, the request SHALL be redirected only if that address is on the broker's own email domain.

#### Scenario: Address on another domain
- **WHEN** a reply from `privacy@broker.example` asks to write to `help@other.example`
- **THEN** the request is not redirected and the person is told to check that address on the broker's website

### Requirement: Teaching unclear replies
When a reply is unclear, the person or the agent SHALL be able to teach a meaning with 2 to 12 words copied from it, containing no name, number, address or link, and later replies with those words SHALL be read with that meaning.

#### Scenario: Taught phrase
- **WHEN** "your file has been purged" is taught as done
- **THEN** a later reply containing those words is classified as done

### Requirement: Inbox reading only looks
Reading the inbox SHALL open only the folders chosen for inbox tracking, read-only, and leave messages unread. It SHALL consider only mail about the person's requests and act only on replies from the broker's own mail domain that name the request. Everything else SHALL be listed for the person to read.

#### Scenario: Reply from an unknown address
- **WHEN** the inbox holds a message naming a request but sent from an address outside the broker's domain
- **THEN** the request is not changed and the message is listed for the person

#### Scenario: Mail outside the chosen folders
- **WHEN** a broker's reply sits in INBOX and only the `brokerbane` folder is chosen
- **THEN** the reply is not read
