# Spec Delta

## Purpose

A broker that says it holds nothing on the person is finished with: it counts as Completed and is not asked again.

## MODIFIED Requirements

### Requirement: Re-request cycle
Each person SHALL have a re-request interval, 90 days by default and between 30 and 365 days, after which a broker that reported deletion is asked again in the next batch; the person SHALL be able to switch the cycle off. A broker that reported holding no record of the person SHALL NOT be asked again.

#### Scenario: Interval passed
- **WHEN** a broker said "deleted" 91 days ago and the interval is 90 days
- **THEN** the next batch of letters includes a new request to that broker

#### Scenario: Cycle off
- **WHEN** the person switches the cycle off
- **THEN** brokers that reported deletion are not asked again

#### Scenario: Broker holds nothing
- **WHEN** a broker replied that it holds no data on the person, and the interval has passed
- **THEN** no new request goes to that broker

### Requirement: Plain status buckets
Every broker for a person SHALL be in exactly one bucket: Not started (no request yet, or a letter not yet sent), In progress (sent, acknowledged or answered), Needs you (a form to fill in, an ID wall, a refusal past the final notice, or a dead address), Monitoring (reported deleted, with the date of the next request) or Completed (reported holding no record, or reported deleted with the cycle switched off). The engine's own state wording SHALL stay visible beside the bucket.

#### Scenario: Broker said "deleted" with the cycle on
- **WHEN** a broker reported deletion and the cycle is on
- **THEN** it shows as Monitoring with its next request date, and "they say deleted" beside it

#### Scenario: Broker holds nothing
- **WHEN** a broker replied that it holds no data on the person
- **THEN** it shows as Completed, with "they hold nothing" beside it, whether the cycle is on or off

#### Scenario: Broker wants its form filled in
- **WHEN** a request is waiting on a web form
- **THEN** it shows as Needs you
