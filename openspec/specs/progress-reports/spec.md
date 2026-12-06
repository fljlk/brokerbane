# progress-reports Specification

## Purpose

Tells each person, once a month, what was done for them and what still needs them, so progress is visible without opening the dashboard.

## Requirements

### Requirement: Monthly report
At the start of each month brokerbane SHALL produce a report per person for the previous month: requests sent, replies received by meaning, brokers that moved to Monitoring, brokers that need the person, complaints ready, and the status buckets at month end, using only recorded events.

#### Scenario: A month with activity
- **WHEN** 20 letters were sent and 6 brokers said "deleted" in November
- **THEN** the December report for November shows 20 sent and 6 "they say deleted"

### Requirement: Reports in the dashboard
Reports SHALL be listed in the dashboard per person, newest first, and any month SHALL be openable.

#### Scenario: Opening an old report
- **WHEN** the person opens the report for September
- **THEN** it shows September's figures as they were produced

### Requirement: Report by email to the person only
When the person switches it on and a mailbox password is stored, the report SHALL be emailed from and to the person's own address and to no one else, without needing approval.

#### Scenario: Email on
- **WHEN** the December report is produced for a person with email reports on
- **THEN** one email goes to that person's own address, and no broker receives anything

### Requirement: Nothing to report
A month with no activity SHALL still produce a short report saying nothing changed and what needs the person, and SHALL NOT be emailed unless something needs the person.

#### Scenario: Quiet month
- **WHEN** a month had no letters, replies or changes and nothing needs the person
- **THEN** a report is listed in the dashboard and no email is sent
