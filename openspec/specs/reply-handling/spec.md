# reply-handling Specification

## Purpose

Turns a broker's reply into a decision: what it means, what state the request is in now, and the answer to send, without ever following a broker's link or giving them more data.

## Requirements

### Requirement: Replies are classified
A reply SHALL be classified as one of: done, no record, click link, wants ID, use form, wants details, refused, received, bounced, moved or unclear, ignoring the text of our own letter quoted in it. A phrase the person taught SHALL decide first; then the rules, with the linked reply classifier reading the replies the rules call unclear, or reading every reply first when the person chose "model first".

#### Scenario: Automatic acknowledgement
- **WHEN** a reply says "We have received your request and will respond within 45 days"
- **THEN** it is classified as received and the request's deadline keeps running

#### Scenario: Model reads a new wording
- **WHEN** the classifier link is on and a reply says "Your profile has been scrubbed from our listings", which no rule matches, and the model answers done above the threshold
- **THEN** the reply is classified as done and the request moves to "they say deleted"

#### Scenario: Rules stand in the default mode
- **WHEN** the classifier link is on in its default mode, the rules read a reply as use form and the model would read it as refused
- **THEN** the reply is classified as use form and the model is not asked

#### Scenario: Taught phrase beats the model
- **WHEN** "your file has been purged" was taught as done, the mode is "model first" and the model reads a reply with those words as refused
- **THEN** the reply is classified as done

#### Scenario: Our quoted letter is not sent
- **WHEN** a reply quotes our request letter below the broker's answer and the classifier link is on
- **THEN** the sentences of our letter are taken out before the text is sent to the model

### Requirement: Answers are written for excuses
For wants ID, wants details and refused, an answer SHALL be written and queued in the outbox; a second refusal SHALL produce a final notice with seven days to act instead.

#### Scenario: Demand for more details
- **WHEN** a broker asks for date of birth and home address
- **THEN** an answer declining to give more details is queued and the request is marked answered

### Requirement: Links are never followed
brokerbane SHALL never open a link from a broker's reply; for click link it SHALL tell the person to check where the link goes and click it themselves only if it is on the broker's own site.

#### Scenario: Verification link
- **WHEN** a reply asks the person to click a link to verify their email
- **THEN** no link is opened and the person is told how to check it

### Requirement: Moved addresses only on the broker's domain
When a reply says to write to another address, the request SHALL be redirected only if that address is on the broker's own email domain.

#### Scenario: Address on another domain
- **WHEN** a reply from `privacy@broker.example` asks to write to `help@other.example`
- **THEN** the request is not redirected and the person is told to check that address on the broker's website

### Requirement: Teaching unclear replies
When a reply is unclear, the person or the agent SHALL be able to teach a meaning with 2 to 12 words copied from it, containing no name, number, address or link, and later replies with those words SHALL be read with that meaning.

#### Scenario: Taught phrase
- **WHEN** "your file has been purged" is taught as done
- **THEN** a later reply containing those words is classified as done

### Requirement: Inbox reading only looks
Reading the inbox SHALL open only the folders chosen for inbox tracking, read-only, and leave messages unread. It SHALL consider only mail about the person's requests and act only on replies from the broker's own mail domain that name the request. Everything else SHALL be listed for the person to read.

#### Scenario: Reply from an unknown address
- **WHEN** the inbox holds a message naming a request but sent from an address outside the broker's domain
- **THEN** the request is not changed and the message is listed for the person

#### Scenario: Mail outside the chosen folders
- **WHEN** a broker's reply sits in INBOX and only the `brokerbane` folder is chosen
- **THEN** the reply is not read

### Requirement: Each reply records who read it
Each reply read SHALL record whether a taught phrase, the model or the rules decided its kind. When the model decided and the rules would have given a different kind other than unclear, both kinds SHALL be recorded and shown with the reply.

#### Scenario: Model filled a gap
- **WHEN** the rules read a reply as unclear and the model reads it as done
- **THEN** the request's history says "Reply: done (model)"

#### Scenario: Model and rules disagree
- **WHEN** the mode is "model first", the model reads a reply as done and the rules would have read it as received
- **THEN** the request's history says "Reply: done (model; rules said received)" and the reply's result names both

#### Scenario: Model unreachable
- **WHEN** the classifier is on but unreachable and the rules read a reply as unclear
- **THEN** the request's history says "Reply: unclear (rules; classifier unreachable)"

### Requirement: Out-of-region replies
A reply saying the broker holds data only on people of the US or of a US state, or that the law it follows applies only to residents there, SHALL be classified as out of region. For a person living outside the US it SHALL close the request as not applicable and mark that broker as out of region for this person; for a person living in the US it SHALL be read as a refusal.

#### Scenario: US residents only, person in France
- **WHEN** a person whose place is `eu` gets the reply "We only maintain information about U.S. residents, so we have no data about you"
- **THEN** it is classified as out of region, the request becomes not applicable, nothing waiting to be sent to that broker for the request remains, and the broker is no longer written to for this person

#### Scenario: CCPA applies to Californians only, person in Texas
- **WHEN** a person whose place is `us_other` gets the reply "The CCPA applies to California residents only"
- **THEN** it is read as a refusal and the usual answer is written

#### Scenario: A mention of California residents is not enough
- **WHEN** a reply says "Your data has been deleted. California residents may also contact the Attorney General"
- **THEN** it is classified as done

#### Scenario: Teaching the kind
- **WHEN** the person teaches a phrase as out of region
- **THEN** later replies with that phrase are classified as out of region
