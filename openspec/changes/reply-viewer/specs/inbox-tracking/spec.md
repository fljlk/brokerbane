# Spec Delta

## Purpose

A broker's reply read from the mailbox is kept with its request and can be read in the dashboard as it was written, with its links one click away, without the mail being able to run anything or tell its sender it was opened.

## ADDED Requirements

### Requirement: Replies kept with their request
Each mail the inbox check matches to a request SHALL be kept, as it arrived, in the person's own data folder and listed on that request, whatever brokerbane made of it (acted on, listed for the person, or not delivered). A mail read twice is kept once.

#### Scenario: A broker answers
- **WHEN** the check matches a broker's reply to a request
- **THEN** the request's page lists the reply with its sender, subject and date

### Requirement: Reading a reply safely
The person SHALL be able to open a kept reply on its request's page. It is shown in a sandboxed frame in which no script runs and nothing is fetched from the internet, and its links open in a new tab; the links are also listed beside it. Only a mail kept for that request SHALL be shown.

#### Scenario: A broker wants a link clicked
- **WHEN** a broker's reply asks the person to confirm their request through a link
- **THEN** the person opens the reply on the request's page and follows the link in one click, in a new tab

#### Scenario: A mail with a tracking image or a script
- **WHEN** a reply carries a remote image or a script
- **THEN** the image is not fetched and the script does not run

#### Scenario: Another request's mail
- **WHEN** a mail name is asked for under a request it does not belong to
- **THEN** nothing is shown and the answer is "not found"

### Requirement: Replies through privacy-request services
A mail from a privacy-request service brokers answer through (such as OneTrust, Transcend, Ketch or Securiti) SHALL be matched to the one open request whose broker its sender name or subject names. It SHALL be acted on only when it also names the request; otherwise it is listed for the person and kept with the request, and nothing changes.

#### Scenario: Confirmation link through OneTrust
- **WHEN** a mail from an onetrust.com address, sent in a broker's name, asks the person to confirm their request and does not carry the reference
- **THEN** it is kept with that broker's request and listed for the person, who can open it and follow the link, and the request does not change

#### Scenario: The service names the request
- **WHEN** such a mail names the request's reference and says the data was deleted
- **THEN** the request moves to "they say deleted"

#### Scenario: Two brokers could match
- **WHEN** the sender name and subject name more than one broker with an open request
- **THEN** the mail is not read
