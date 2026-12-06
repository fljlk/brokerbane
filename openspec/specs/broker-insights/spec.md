# broker-insights Specification

## Purpose

Helps a person decide which brokers matter most and see how each one behaves, using only facts with a source: registry disclosures, reviewed evidence and the person's own request history.

## Requirements

### Requirement: Broker category
Each broker SHALL have a category: people search, marketing, risk and identity, financial, recruitment, health, platform, or unknown, taken only from a reviewed source with an evidence link; with no source the category SHALL be unknown.

#### Scenario: No evidence
- **WHEN** a registered broker has no reviewed category
- **THEN** it shows as unknown, never as a guess

### Requirement: Severity with its reason
Each broker SHALL have a severity of high, medium, low or unknown, derived by a published rule from its category and registry disclosures (such as collecting precise geolocation, minors' data or reproductive health data), and SHALL show the reason for its severity.

#### Scenario: People search site
- **WHEN** a broker's category is people search
- **THEN** its severity is high and the reason says it publishes profiles anyone can look up

#### Scenario: Geolocation disclosure
- **WHEN** a broker's registry entry says it collects precise geolocation
- **THEN** its severity is high and the reason cites that registry entry

### Requirement: Compliance from the instance's own history
Each broker SHALL have a compliance rating computed only from requests in this instance: compliant (every final answer within the legal deadline), inconsistent (an answer after the deadline or only after a reminder), resistant (a refusal, an ID wall, or no answer after a reminder), or not rated yet (no request has reached its deadline).

#### Scenario: First request still open
- **WHEN** a broker's only request was sent ten days ago
- **THEN** its compliance is not rated yet

#### Scenario: Answer after a reminder
- **WHEN** a broker answered "deleted" only after a reminder
- **THEN** its compliance is inconsistent

### Requirement: Response time from own history
Each broker that has answered SHALL show the median days from sending to its final answer across this instance's requests, labelled as this instance's figure; no figure SHALL be shown for a broker that has not answered.

#### Scenario: Two answers
- **WHEN** a broker answered two requests in 12 and 20 days
- **THEN** its response time shows 16 days

### Requirement: Filters
The broker overview SHALL filter by status bucket, category, severity and compliance, and search by name, with the filters kept in the URL.

#### Scenario: High-severity people search sites not started
- **WHEN** the person filters to people search, high severity, Not started
- **THEN** only brokers matching all three are listed
