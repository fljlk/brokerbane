# deletion-requests Specification

## Purpose

Defines the deletion and opt-out requests brokerbane makes in a person's name: who they are from, what they give away, which law they quote, and when an answer is due.

## Requirements

### Requirement: Minimum profile
A person's profile SHALL hold their full legal name, an email address, an optional second email address, city, region, country and where they live (one of the supported places), and SHALL NOT ask for a street address, birthday, phone number or identity document.

#### Scenario: Name without letters
- **WHEN** a profile is saved with a name that contains no letters
- **THEN** it is refused with a message asking for the full legal name

#### Scenario: One name only
- **WHEN** a profile is saved with a single name, as some people legally have
- **THEN** it is accepted, as upstream does

### Requirement: Letters give the minimum
Every request letter SHALL give the broker only the person's name, email address(es) and city and region, and SHALL tell the broker to use them for nothing but the request.

#### Scenario: Letter content
- **WHEN** a letter is written for a person whose profile is complete
- **THEN** the letter contains their name, email and city, and no street address, birthday, phone number or identity document

### Requirement: Letters quote the person's law
Each letter SHALL quote the privacy law of the place the person lives, and fall back to the broker's own privacy policy where no supported law applies.

#### Scenario: Person in the EU
- **WHEN** a person living in the European Union writes to a broker
- **THEN** the letter invokes GDPR Articles 17 and 21

### Requirement: Never twice for the same request
A broker SHALL NOT receive a second first letter while a request to it is open; it SHALL be asked again only after it reported the deletion or no record, and only once the re-request interval has passed.

#### Scenario: Writing the next batch twice
- **WHEN** letters are written twice in a row
- **THEN** the second batch contains no broker from the first

### Requirement: Legal deadline
Once a letter is sent, its request SHALL be due after the response period of the person's law (for example 45 days under the CCPA, 30 under the GDPR).

#### Scenario: Marked sent
- **WHEN** a CCPA letter is marked sent on 1 March
- **THEN** the request is due on 15 April

### Requirement: Two ways to send
A letter SHALL be sendable either through the person's own mailbox, with the credential their provider takes (an app password, a Microsoft sign-in, a Proton Bridge password or an SMTP token), or by the person from their own mail app, after which they mark it sent. Both ways SHALL keep to the mailbox's sending limits.

#### Scenario: Bounce while sending
- **WHEN** the mail server refuses a broker's address as unknown
- **THEN** the request moves to the broker's web form if it has one, otherwise it is marked as a dead address, and the other letters still go

#### Scenario: Outlook.com through Microsoft sign-in
- **WHEN** an Outlook.com mailbox is connected with Microsoft sign-in and a send is approved
- **THEN** the letters are sent through Outlook's SMTP server with the OAuth token, within the mailbox's caps
