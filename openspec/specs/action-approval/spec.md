# action-approval Specification

## Purpose

Keeps the person in charge of everything that leaves their machine or speaks in their name, while letting them hand over full control explicitly when they want the agent to run unattended.

## Requirements

### Requirement: Actions are classed by consequence
Every agent tool SHALL belong to one class: `sends` (`fdb_send`), `identity` (`fdb_setup`), `records` (`fdb_mark_sent`, `fdb_form_demands_id`, creating a task, confirming a custom removal's contact), or `routine` (every other tool, including reading a site's pages for a custom removal and emailing a report to the person's own address).

#### Scenario: Class of a tool
- **WHEN** a client reads the tool catalogue
- **THEN** each tool carries its class, and `fdb_send` is `sends`

### Requirement: Autonomy setting
The instance SHALL have an autonomy setting, `ask` by default or `autonomous`, changed only by the signed-in person from the settings.

#### Scenario: Default autonomy
- **WHEN** a new instance starts for the first time
- **THEN** autonomy is `ask`

### Requirement: What needs approval
In `ask` mode, `sends`, `identity` and `records` actions SHALL wait for approval. In `autonomous` mode only `identity` actions SHALL wait. `routine` actions SHALL never wait.

#### Scenario: Agent sends in ask mode
- **WHEN** the agent calls `fdb_send` with autonomy `ask`
- **THEN** nothing is sent, an approval is created showing how many letters would go and to which brokers, and the run waits

#### Scenario: Agent sends in autonomous mode
- **WHEN** the agent calls `fdb_send` with autonomy `autonomous`
- **THEN** the letters are sent without an approval and the step is shown in the chat

#### Scenario: Agent sets the profile in autonomous mode
- **WHEN** the agent calls `fdb_setup` with autonomy `autonomous`
- **THEN** an approval showing every value it would save is created and the run waits

### Requirement: Deciding an approval
The person SHALL be able to approve or decline each pending approval from the chat or the dashboard; approving SHALL run the action exactly once with the arguments shown, and declining SHALL tell the agent the person declined.

#### Scenario: Approve
- **WHEN** the person approves a pending `fdb_send`
- **THEN** the send runs once, its result becomes the tool result, and the agent run resumes

#### Scenario: Decline
- **WHEN** the person declines a pending `fdb_setup`
- **THEN** nothing changes in the engine, the agent receives "The person declined this action", and the run resumes

#### Scenario: Approving twice
- **WHEN** an approval that was already decided is approved again
- **THEN** the request is refused and nothing runs a second time

### Requirement: Approvals survive restarts
Pending approvals SHALL persist across restarts and stay pending until decided; a run waiting on one SHALL resume after the decision even if the service restarted in between.

#### Scenario: Restart while waiting
- **WHEN** the service restarts while a run waits on an approval
- **THEN** the approval is still pending, and approving it resumes the run

### Requirement: Tasks obey the same rules
A task SHALL NOT bypass approval: a scheduled task that would perform a `sends` action in `ask` mode SHALL create an approval instead and finish with status `waiting for approval`.

#### Scenario: Weekly routine with send in ask mode
- **WHEN** a weekly task configured to send runs with autonomy `ask`
- **THEN** letters are written, an approval to send them is created, and nothing is sent until it is approved
