# task-runner Specification

## Purpose

Lets the person launch the engine's jobs, and agent jobs, once or on a schedule, and see every run with what it did, so the work keeps going without anyone remembering to do it.

## Requirements

### Requirement: Task kinds
The service SHALL offer these task kinds, each run for one person of the household: `routine` (the engine routine including due re-requests, optionally reading the inbox and sending), `refresh_brokers`, `write_letters` (limit, match), `send` (limit), `check_inbox`, `chase`, `report` (produce last month's report), and `agent` (a free-text instruction run by the agent without a person watching).

#### Scenario: Monthly report task
- **WHEN** a new person is added
- **THEN** a monthly `report` task is created for them, enabled, running on the 1st at 08:00 in the instance time zone

#### Scenario: Launching a kind
- **WHEN** the person launches `write_letters` with limit 10 and match "people"
- **THEN** a run starts that calls the engine to write at most 10 letters to brokers whose name contains "people"

### Requirement: Run once or on a schedule
A task SHALL be run immediately, or saved with a schedule of every N hours, daily at a time, weekly on a day at a time, or monthly on a day (1 to 28) at a time, in the instance's configured time zone; saved tasks SHALL be enabled or disabled without deleting them.

#### Scenario: Weekly schedule
- **WHEN** a task is saved to run weekly on Monday at 09:00 and the instance time zone is Europe/Paris
- **THEN** its next run is the next Monday at 09:00 Paris time, and it runs then

#### Scenario: Disabled task
- **WHEN** a saved task is disabled
- **THEN** it does not run on schedule and can still be launched by hand

### Requirement: Missed runs
If the service was down when a scheduled run was due, it SHALL run that task once after starting, not once per missed occurrence.

#### Scenario: Down for three weeks
- **WHEN** a weekly task's service was down for three weeks and starts again
- **THEN** the task runs once, and its next run is computed from now

### Requirement: Runs are recorded
Every run SHALL record its task, trigger (`manual`, `schedule` or `agent`), start and end times, status (`running`, `succeeded`, `failed`, `waiting for approval`, `stopped`), the engine's result, a readable summary and a log.

#### Scenario: Failed run
- **WHEN** a `send` run fails because the mail server rejects the password
- **THEN** the run is `failed`, its summary says the mail server refused the password, and earlier letters the engine recorded as sent stay sent

### Requirement: One run of a task at a time
A task SHALL NOT start while a previous run of the same task is still running; a scheduled trigger that finds it running SHALL be skipped and noted.

#### Scenario: Overlapping schedule
- **WHEN** an hourly task's run takes longer than an hour
- **THEN** the next trigger is skipped and the skip is recorded on the task

### Requirement: Default schedule
A new instance SHALL offer, once the profile is set, to create a weekly `routine` task without sending, and SHALL NOT create it without the person's consent.

#### Scenario: Profile just set
- **WHEN** the profile has just been saved and no task exists
- **THEN** the dashboard offers to create the weekly routine, and no task exists until the person accepts

### Requirement: Agent tasks
An `agent` task SHALL run its instruction in a new conversation marked as started by a task, subject to the same approvals, and the run SHALL link to that conversation.

#### Scenario: Nightly reply handling
- **WHEN** an agent task "read new replies and write the answers" runs at night
- **THEN** a conversation records the agent's steps, any answer it wants to send waits for approval in `ask` mode, and the run links to the conversation
