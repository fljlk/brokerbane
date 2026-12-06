# broker-registry Specification

## Purpose

Defines which companies brokerbane writes to: data brokers taken from official public registries, plus the ones a person adds, with the person deciding who gets a letter.

## Requirements

### Requirement: Brokers come from official registries
The broker list SHALL contain only companies from official public data-broker registries (California, Oregon, Texas), reviewed additions, platforms the person names, and brokers the person adds; nothing SHALL be added because a program guessed.

#### Scenario: Refreshing the list
- **WHEN** the broker list is refreshed with internet access
- **THEN** California's live registry is read and merged with the bundled copy of the other registries

#### Scenario: No internet
- **WHEN** the list is refreshed and no registry can be reached
- **THEN** the bundled copy is used and the person is told the list was not refreshed

### Requirement: One company, one entry
A company registered in more than one registry SHALL be written to once.

#### Scenario: Registered in two states
- **WHEN** a company appears in both the California and the Texas registry
- **THEN** only one request is ever written to it, and a request to either entry counts as asking the company

### Requirement: The person chooses who is written to
The person SHALL be able to search the list, skip brokers by name (removing any unsent letter to them) and undo a skip.

#### Scenario: Skipping
- **WHEN** the person skips brokers matching "advertising"
- **THEN** no letter is written to them, and unsent letters already written to them are discarded

### Requirement: Platforms only when named
Social media, shops and big-tech platforms SHALL never be written to unless the person names one, and SHALL show their own privacy, data-download and account-deletion pages.

#### Scenario: Writing the next batch
- **WHEN** the next batch of letters is written without naming a platform
- **THEN** no platform receives a letter

### Requirement: Adding a broker by hand
The person SHALL be able to add a broker with a name and a privacy email address published on the broker's own site.

#### Scenario: Missing email
- **WHEN** the person adds a broker with a name and no email address
- **THEN** it is refused with a message asking for the privacy email address
