# broker-registry Specification

## Purpose

Defines which companies brokerbane writes to: data brokers taken from official public registries, plus the ones a person adds, with the person deciding who gets a letter.

## Requirements

### Requirement: Brokers come from official registries
The broker list SHALL contain only:

- companies from official public data-broker registries (California, Oregon, Texas and Vermont);
- reviewed additions;
- lists the operator imports under a named source;
- platforms the person names;
- brokers the person adds.

Nothing SHALL be added because a program guessed.

#### Scenario: Refreshing the list
- **WHEN** the broker list is refreshed with internet access
- **THEN** California's live registry is read and merged with the bundled copy of the other registries

#### Scenario: No internet
- **WHEN** the list is refreshed and no registry can be reached
- **THEN** the bundled copy is used and the person is told the list was not refreshed

#### Scenario: Importing Vermont
- **WHEN** the operator imports the CSV downloaded from Vermont's Secretary of State
- **THEN** its brokers join the list under "Vermont registry", companies already listed are not added twice, and a file whose column headings differ from the published ones is refused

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

### Requirement: One list for the instance
The registry list SHALL be kept once for the instance, and a refresh SHALL apply it to every person. Each person's skips, requests and brokers added by hand SHALL stay theirs.

#### Scenario: Refresh by one person
- **WHEN** Alex refreshes the broker list
- **THEN** Sam's list is refreshed too, Sam's skips are kept, and Alex's hand-added brokers do not appear for Sam

#### Scenario: Upgrading from per-person lists
- **WHEN** an instance where only Alex had loaded the list is upgraded
- **THEN** the instance list is built from Alex's copy, and Sam sees every broker Not started

### Requirement: Imported lists
The operator SHALL be able to import a CSV or JSON file of brokers (name, email, website, rights page) under a source name of their choosing. Imported brokers SHALL be marked "imported by you" with that name, SHALL go through the same one-company-one-entry merge, and SHALL be counted apart from the official registries. Rows without a name, or without either an email or a rights page, SHALL be skipped and counted in the result.

#### Scenario: Import with bad rows
- **WHEN** the operator imports 40 rows, 3 of them with no email and no rights page
- **THEN** 37 brokers are imported under the given source name and the result says 3 rows were skipped

### Requirement: Sources are shown
The Brokers screen SHALL show each source of the list with its count, when it was last refreshed or imported, and a link to its official page or the name of the imported file.

#### Scenario: Sources panel
- **WHEN** the person opens the Brokers screen
- **THEN** they see California, Oregon, Texas and Vermont (where imported), reviewed additions, platforms and any imported lists, each with a count and a date
