## MODIFIED Requirements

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

## ADDED Requirements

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
