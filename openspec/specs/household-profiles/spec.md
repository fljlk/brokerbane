# household-profiles Specification

## Purpose

Lets one instance look after a household: each person has their own profile, mailbox, requests and history, and letters always go out in that person's own name.

## Requirements

### Requirement: People in an instance
An instance SHALL hold one or more people, up to 10, each with a display name; the instance SHALL start with one, and the signed-in operator SHALL be able to add, rename and remove people. A person added SHALL start with the instance's broker list.

#### Scenario: Adding a person
- **WHEN** the operator adds "Sam"
- **THEN** Sam has an empty profile, no requests and no tasks, and appears in the person switcher

#### Scenario: New person's progress
- **WHEN** the operator adds "Sam" to an instance whose list holds 520 brokers that can be written to
- **THEN** Sam's Overview shows 520 Not started

### Requirement: Separate records per person
Each person's profile, broker choices, requests, letters, replies, mailbox password, re-request interval, conversations and tasks SHALL be kept apart from every other person's.

#### Scenario: Sending for one person
- **WHEN** the send task runs for Sam
- **THEN** only Sam's letters are sent, from Sam's mailbox, signed with Sam's profile

### Requirement: Current person
Every screen, the agent and every task SHALL act for one person at a time, shown on screen; switching person SHALL change what every screen shows.

#### Scenario: Switching
- **WHEN** the operator switches from Alex to Sam on the Requests screen
- **THEN** the screen lists Sam's requests only

### Requirement: Household view
The Overview SHALL offer a household view summing each person's status buckets, with a line per person.

#### Scenario: Two people
- **WHEN** Alex has 40 requests in progress and Sam has 12
- **THEN** the household view shows 52 in progress, with Alex 40 and Sam 12

### Requirement: Removing a person
Removing a person SHALL require typing their display name, and SHALL delete their records, letters and stored mailbox password.

#### Scenario: Confirmation mismatch
- **WHEN** the operator types a different name in the confirmation
- **THEN** nothing is deleted
