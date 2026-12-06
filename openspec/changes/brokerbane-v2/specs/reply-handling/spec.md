# Spec Delta

## Purpose

Inbox reading looks only in the folders the person chose for it.

## MODIFIED Requirements

### Requirement: Inbox reading only looks
Reading the inbox SHALL open only the folders chosen for inbox tracking, read-only, and leave messages unread. It SHALL consider only mail about the person's requests and act only on replies from the broker's own mail domain that name the request. Everything else SHALL be listed for the person to read.

#### Scenario: Reply from an unknown address
- **WHEN** the inbox holds a message naming a request but sent from an address outside the broker's domain
- **THEN** the request is not changed and the message is listed for the person

#### Scenario: Mail outside the chosen folders
- **WHEN** a broker's reply sits in INBOX and only the `brokerbane` folder is chosen
- **THEN** the reply is not read
