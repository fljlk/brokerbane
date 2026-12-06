# broker-regions Specification

## Purpose

Decides which brokers can plausibly hold a person's data, from the regions each broker holds people of and where the person lives, so that letters, reminders and re-requests go only where they can matter, and the person can still choose otherwise.

## Requirements

### Requirement: Every broker has regions
Every broker on the list SHALL carry the regions whose people it holds, as place keys the letters use (such as `eu`, `uk`, `california`, `us_other`) or `global`, together with where that answer came from: a registry, the broker's domain, reviewed evidence, or not known.

#### Scenario: Registry broker
- **WHEN** a company comes only from the California registry and its website and privacy address end in `.com`
- **THEN** its regions are `california` and `us_other`, from the registry

#### Scenario: Reviewed addition held to one place
- **WHEN** a reviewed addition lists `only: ["eu"]` with evidence
- **THEN** its regions are `eu`, from reviewed evidence

#### Scenario: Platform, imported list or hand-added broker
- **WHEN** a broker is a platform, comes from an imported list or was added by the person
- **THEN** its regions are `global`, marked as not known for imported lists

### Requirement: Country domains add a region
A broker whose own website or privacy address is under a country domain SHALL also hold that country's place: an EEA domain or `.eu` adds `eu`, `.uk` adds `uk`, `.ch` adds `switzerland`, and so on for each place with a law. Domains used as generic names (such as `.io`, `.ai`, `.co`, `.tv`, `.me`) SHALL add nothing.

#### Scenario: Registry broker with a German website
- **WHEN** a company from the Texas registry has its website at a `.de` address
- **THEN** its regions are `california`, `us_other` and `eu`

#### Scenario: Generic domain
- **WHEN** a registry company's website is at a `.io` address
- **THEN** its regions stay `california` and `us_other`

### Requirement: Reviewed region corrections win
A reviewed correction in the shipped list SHALL be able to set a broker's regions by its key, with a link to evidence read on the broker's own pages and the date it was read; it SHALL replace what is derived. A correction without evidence SHALL be ignored.

#### Scenario: GDPR representative named
- **WHEN** a correction gives a California registry company the regions `global` with a link to its privacy notice naming a GDPR Article 27 representative
- **THEN** the company is relevant to people everywhere, and its regions show as from reviewed evidence

### Requirement: One company, all its regions
When several entries are one company, the company SHALL hold the regions of every entry.

#### Scenario: Same company in a registry and in the reviewed additions
- **WHEN** a company from the Oregon registry is the same company as a reviewed addition held to `eu`
- **THEN** the one entry kept holds `california`, `us_other` and `eu`

### Requirement: Relevance to a person
A broker SHALL be relevant to a person when it holds `global` or the person's place, unless the broker marked itself out of region for this person, or when the person included it. With "every region" switched on, every broker not marked out of region SHALL be relevant.

#### Scenario: Person in France
- **WHEN** a person whose place is `eu` looks at a broker known only from the California registry
- **THEN** the broker is not relevant to them

#### Scenario: Every region
- **WHEN** the same person switches "every region" on
- **THEN** the broker is relevant, unless it answered that it holds only people elsewhere

### Requirement: Only relevant brokers are written to
A new batch of letters or form sheets, and the re-request after a deletion, SHALL go only to relevant brokers. An unsent first letter or form sheet to a broker that is no longer relevant SHALL be set aside, as a skip does.

#### Scenario: Next batch for a person in France
- **WHEN** letters are written for a person whose place is `eu`
- **THEN** reviewed EU brokers and brokers with an EU domain receive letters, and US registry brokers do not

#### Scenario: Unsent letters after the upgrade
- **WHEN** a person in France has unsent first letters to US-only registry brokers
- **THEN** those letters are set aside at the next batch and the result says how many

### Requirement: Brokers outside the region are not chased
An open request to a broker that is not relevant SHALL get no reminder and SHALL not be listed for a complaint. A reply from that broker SHALL still be read and acted on.

#### Scenario: Silent US broker
- **WHEN** a request sent to a US-only broker by a person in France passes its deadline without an answer
- **THEN** no reminder is written and it is not listed for a complaint

#### Scenario: US broker asks for ID
- **WHEN** that broker replies asking for a copy of an identity document
- **THEN** the reply is read and the usual answer declining it is written

### Requirement: The person can include brokers
The person SHALL be able to include a broker that is not relevant, which makes it relevant to them until they set it back, and to switch "every region" on or off. Including a broker SHALL clear an out-of-region mark on it. These choices SHALL be kept per person.

#### Scenario: Including a US broker
- **WHEN** a person in France includes a broker known only from the Texas registry
- **THEN** the next batch writes to it, and other people in the household are not affected

#### Scenario: Setting a broker back
- **WHEN** the person sets that broker back
- **THEN** it follows its regions again and an unsent letter to it is set aside
