# follow-up-escalation Specification

## Purpose

Keeps pressure on brokers that go quiet or refuse, ending with the regulator, and keeps the record honest about what a broker has actually done.

## Requirements

### Requirement: Reminders after the deadline
When a request's deadline passes without a final answer, one reminder SHALL be written (or placed on the forms list for a form-only broker), giving the broker 14 more days.

#### Scenario: Silent broker
- **WHEN** a sent request passes its deadline with no reply
- **THEN** a reminder is queued in the outbox, and the request is not reminded again

### Requirement: Complaint routes
For a broker that refused twice and ignored the final notice, never answered after a reminder, or hides behind a form that demands ID, brokerbane SHALL show the regulator that takes complaints under the person's law, how to file, and what to include.

#### Scenario: Ignored final notice
- **WHEN** seven days pass after a final notice without the broker acting
- **THEN** the request lists the regulator, the filing route and the documents to attach

#### Scenario: No regulator
- **WHEN** the person's place has no regulator for this
- **THEN** no complaint route is shown and the request says no law backs it further

### Requirement: Honest outcome wording
brokerbane SHALL describe a broker's claimed deletion as "they say deleted" and SHALL NOT describe any request as deleted on the strength of a letter having been sent.

#### Scenario: Broker confirms deletion
- **WHEN** a broker replies that the data has been deleted
- **THEN** every screen and report labels that request "they say deleted"
