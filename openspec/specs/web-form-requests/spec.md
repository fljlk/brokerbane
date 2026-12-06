# web-form-requests Specification

## Purpose

Handles brokers that publish no privacy email or insist on their own web form: the person gets the form and exactly what to paste, and the request does not die when a form demands ID.

## Requirements

### Requirement: Form sheet
For a broker with no email address, or one that answered "use our form", brokerbane SHALL provide the broker's own form address and the exact values to enter, including the request text with its reference.

#### Scenario: Broker answers "use our form"
- **WHEN** a broker's reply says requests are only accepted through its online form
- **THEN** the request is moved to the forms list with the form address and the values to paste

### Requirement: The person submits
brokerbane SHALL NOT solve a CAPTCHA, submit a form or upload a document; the person submits the form and then records it as submitted, which starts the legal deadline.

#### Scenario: Recording a submitted form
- **WHEN** the person marks a form request as submitted
- **THEN** the request moves to `sent` with its deadline

### Requirement: A form demanding ID does not end the request
When the person reports that a broker's form demands an identity document, the request SHALL continue in writing to the broker's privacy address, asking it to verify from what it already holds and at least to stop selling or sharing; with no address, it SHALL go straight to the complaint route.

#### Scenario: Form demands a passport
- **WHEN** the person reports that a broker's form demands a passport scan and the broker has a privacy email
- **THEN** a letter refusing to send ID is written to that address and placed in the outbox

#### Scenario: No address at all
- **WHEN** the same happens for a broker with no email address
- **THEN** the request is marked as an ID wall and the complaint route for the person's law is shown
