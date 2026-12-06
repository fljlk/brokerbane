## MODIFIED Requirements

### Requirement: Overview leads with progress
The Overview SHALL lead with the current person's brokers by status bucket (Not started, In progress, Needs you, Monitoring, Completed) as the screen's main object, then requests sent, overdue, letters waiting, the next re-request date, the next scheduled run and the latest runs, using only figures the engine and the service report. Not started SHALL count only brokers relevant to where the person lives, and the Overview SHALL say how many brokers are outside that region and not written to.

#### Scenario: Fresh instance
- **WHEN** the current person has no profile
- **THEN** the Overview shows no figures and leads to setting up the profile, through a form or by asking the agent

#### Scenario: Engine wording
- **WHEN** requests exist in state `done`
- **THEN** they are counted under Monitoring or Completed and labelled "they say deleted", never "deleted"

#### Scenario: Person in France
- **WHEN** the current person lives in the EU and 726 brokers on the list hold only US residents
- **THEN** those brokers are not counted as Not started, and the Overview says 726 brokers are outside their region, with a link to them on the Brokers screen

### Requirement: Brokers screen
The Brokers screen SHALL list every broker with category, severity and its reason, compliance rating, this instance's response time, status bucket and the regions it holds people of with where that comes from, with the filters of the broker-insights capability and a region filter (where the person lives, outside it, every region), and let the person skip or unskip a broker, include or set back a broker outside their region, and switch "every region" on or off.

#### Scenario: Skipping from the list
- **WHEN** the person skips a broker from the Brokers screen
- **THEN** it shows as skipped and receives no letter

#### Scenario: Default region filter
- **WHEN** a person in France opens the Brokers screen without a region in the address
- **THEN** only brokers relevant to them are listed, and the filter says "Where you live"

#### Scenario: Including a broker from the list
- **WHEN** the person filters to "Outside where you live" and includes a broker
- **THEN** the broker shows as included and the next batch of letters writes to it

#### Scenario: Broker that answered it holds only US residents
- **WHEN** a broker closed a request as not applicable for this person
- **THEN** its row says it answered that it holds only people elsewhere, and offers to include it again
