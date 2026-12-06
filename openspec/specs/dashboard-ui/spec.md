# dashboard-ui Specification

## Purpose

Gives each person one place to see where every broker stands, follow automated and custom removals, launch tasks, talk to the agent, decide approvals and configure the instance, in a browser on a phone or a desktop. Its structure follows what people know from commercial removal services, in brokerbane's own design.

## Requirements

### Requirement: Screens
The dashboard SHALL have these screens in a persistent navigation: Overview, Removals, Custom removals, Brokers, Outbox, Tasks, Agent, Reports and Settings, with a person switcher and the count of pending approvals visible on every screen.

#### Scenario: Pending approvals badge
- **WHEN** two approvals are pending for the current person
- **THEN** the navigation shows 2 next to Agent on every screen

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

### Requirement: Removals screen
The Removals screen SHALL list automated removal requests in a table with reference, broker, status bucket, engine state, last update, deadline and next re-request, filterable by bucket and overdue and searchable by broker, with filters in the URL; opening one SHALL show its trail, letter, answers and a box to paste a reply.

#### Scenario: Shareable filter
- **WHEN** the person filters to Needs you and reloads the page
- **THEN** the same filter is applied

#### Scenario: Pasting a reply
- **WHEN** the person pastes a reply on a request's page and submits it
- **THEN** the engine reads it and the page shows the meaning and any answer written

### Requirement: Custom removals screen
The Custom removals screen SHALL let the person submit a page address and list each custom removal with its site, the contact found and where, its status, and the action it waits on.

#### Scenario: Contact waiting for confirmation
- **WHEN** a privacy address was found for a submitted site
- **THEN** the row shows the address, the page it came from, and confirm and edit buttons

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

### Requirement: Outbox screen
The Outbox SHALL list every letter waiting to be sent, with buttons to:

- open it in the person's mail app;
- copy the address, subject and body;
- mark it sent;
- send all through the mailbox when a credential is stored, following the approval rules and the sending limits.

At the top it SHALL show the count sent in the current day and week against the caps, any pause in force and when the next letter may go.

#### Scenario: Sending by hand
- **WHEN** the person opens a letter in their mail app, sends it, and presses "Mark sent"
- **THEN** the request moves to In progress with its deadline, leaves the outbox, and today's count goes up by one

### Requirement: Tasks screen
The Tasks screen SHALL list saved tasks with schedule, enabled state, last and next run; let the person create, edit, enable, disable, delete and run a task; and list runs with status, summary and log.

#### Scenario: Run now
- **WHEN** the person presses "Run now" on a task
- **THEN** a run appears with status `running` and updates to its final status without a page reload

### Requirement: Agent screen
The Agent screen SHALL show the current person's conversations and the open conversation with its steps, a message box, a stop button during a run, and approval cards with approve and decline buttons inline.

#### Scenario: Approval inline
- **WHEN** the agent waits on an approval to send 12 letters
- **THEN** the conversation shows a card naming the action, the 12 brokers, and approve and decline buttons

### Requirement: Reports screen
The Reports screen SHALL list the current person's monthly reports and open any one.

#### Scenario: Opening a report
- **WHEN** the person opens last month's report
- **THEN** it shows that month's figures as produced

### Requirement: Settings screen
The Settings screen SHALL edit, for the current person, the profile (with the place search), the mailbox (provider, sign-in, test), hands-off mode, sending limits, inbox tracking, re-request interval and report email; and, for the instance, the people, the vault, the LLM connection (presets, sign-in, model list, test, data disclosure), autonomy, time zone, online place lookup and sign-in password.

#### Scenario: Stored secret
- **WHEN** a mailbox password is stored
- **THEN** Settings shows that one is stored and offers replace and remove, and never shows its value

#### Scenario: Vault locked
- **WHEN** the vault is locked
- **THEN** every screen shows a "Vault locked" notice with an unlock action, and Settings shows each secret as stored but locked

### Requirement: Every data region has four states
Each region that loads data SHALL render loading, empty, error and full states; the empty state SHALL say what belongs there and offer the one action that fills it.

#### Scenario: No letters waiting
- **WHEN** the outbox is empty
- **THEN** it says no letters are waiting and offers to write the next batch

### Requirement: Own visual identity
The dashboard SHALL use brokerbane's own design and wording and SHALL NOT reproduce another product's logo, illustrations, colours or copy.

#### Scenario: Review before release
- **WHEN** the dashboard is reviewed before a release
- **THEN** every screen uses brokerbane's tokens, fonts and wording

### Requirement: Accessible and responsive
The dashboard SHALL be usable by keyboard with a visible focus on every control, meet WCAG AA contrast, honour reduced motion, and work from 360px wide without horizontal scrolling.

#### Scenario: Phone width
- **WHEN** the dashboard is opened 375px wide
- **THEN** the navigation collapses to a menu, tables scroll inside their own region, and the page does not scroll sideways

### Requirement: No external requests from the browser
The dashboard SHALL load every script, style and font from the instance itself.

#### Scenario: Offline network
- **WHEN** the instance runs on a network with no internet access
- **THEN** the dashboard loads completely with its own fonts

### Requirement: Reply classifier on the Model page
Settings → Model SHALL edit the instance's reply classifier link below the agent's model connection: on or off, kind, address, model, API key, label map, when the model is asked, threshold, timeout, the opt-in for a public host, the test and the data disclosure.

#### Scenario: Opening the Model page
- **WHEN** the person opens Settings → Model on an instance that never linked a classifier
- **THEN** the reply classifier link appears below the agent's model connection, switched off, with its own disclosure worded from its address

#### Scenario: Public address entered
- **WHEN** the person enters a public address for the classifier
- **THEN** an opt-in checkbox naming that host appears, unticked, and the link shows as off until it is ticked and saved

#### Scenario: Value set in the environment
- **WHEN** the classifier's address is set by environment variable
- **THEN** the address field is shown locked, with the reason
