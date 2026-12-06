# send-pacing Specification

## Purpose

Keeps each person's mailbox from being blocked by its provider for sending many similar letters to new recipients, whether brokerbane sends them or the person sends them by hand.

## Requirements

### Requirement: Daily and weekly caps per mailbox
Each mailbox SHALL have a cap per rolling 24 hours and per rolling 7 days, defaulting to the provider's entry in the catalogue (for example Outlook.com 10 a day and 50 a week, Gmail 40 a day and 200 a week). The person SHALL be able to lower a cap freely. They SHALL be able to raise it only up to the ceiling (10% of the provider's published daily limit, or twice the default where none is published), and only after confirming a warning.

#### Scenario: Cap reached by automatic sending
- **WHEN** an Outlook.com mailbox has sent 10 letters in the last 24 hours and a send task runs
- **THEN** no letter is sent, the remaining letters wait, and the outbox shows when the next one may go

#### Scenario: Raising past the ceiling
- **WHEN** the person sets a Gmail daily cap above 50
- **THEN** it is refused, naming the ceiling

### Requirement: Letters sent by hand count
Every letter marked sent by hand SHALL count towards the same caps. Beyond a cap, marking or opening another letter SHALL ask the person to confirm a warning naming the provider, rather than refusing.

#### Scenario: Sending by hand past the cap
- **WHEN** the person has marked 10 letters sent today from an Outlook.com address and opens the eleventh
- **THEN** the outbox warns that Outlook may block the mailbox if more are sent today, and lets the person go on only after confirming

### Requirement: Spacing between automatic sends
Automatic sends from one mailbox SHALL be at least 3 and at most 9 minutes apart, chosen at random, and each send SHALL be one letter on its own connection.

#### Scenario: Batch of five
- **WHEN** a send task is approved for 5 letters
- **THEN** the letters go out one at a time over roughly 12 to 36 minutes, and the task shows its progress

### Requirement: Warm-up for a new mailbox
For the first 14 days after brokerbane first sends from a mailbox, its caps SHALL be halved, rounded up.

#### Scenario: Second day of use
- **WHEN** a Gmail mailbox was first used yesterday
- **THEN** its daily cap today is 20

### Requirement: Back off at the first throttle signal
When the provider answers with a throttling or blocking signal (SMTP 421 or 4.7.x, 5.4.5, a 5.7.x refusal about spam, limits or blocking, Outlook's outbound-spam refusal, or a failed sign-in right after successful sends), automatic sending for that mailbox SHALL stop for 48 hours. Its caps SHALL be halved for 7 days, and a Needs-you item SHALL explain what happened and link to the provider's unblock or help page.

#### Scenario: Outlook refuses as spam
- **WHEN** Outlook.com refuses a letter with an outbound-spam error
- **THEN** no further letter is sent from that mailbox for 48 hours, the refused letter stays in the outbox, and the person sees a Needs-you item with Microsoft's unblock page

### Requirement: No rewording to avoid filters
Letters SHALL NOT be altered to look different from one another in order to avoid spam detection.

#### Scenario: Two letters under the same law
- **WHEN** two letters under the same law are sent to two brokers
- **THEN** their text differs only in what the core puts there (the broker, the reference and the dates)

### Requirement: The pace is visible
The Overview and the Outbox SHALL show the count sent in the current day and week against the caps, any pause in force with its end, and the expected date the waiting letters will all have gone at the current pace.

#### Scenario: Large first round
- **WHEN** 480 letters are waiting for an Outlook.com mailbox with caps of 10 a day and 50 a week
- **THEN** the outbox shows that at this pace they will all have gone in about 10 weeks
