# custom-removals Specification

## Purpose

Covers sites that are on no registry: the person points at a page that shows their data, and brokerbane finds how to reach that site and files the request like any other.

## Requirements

### Requirement: Submit a page
The person SHALL be able to submit the address of a web page that shows their personal data, with an optional note, from the dashboard or the chat.

#### Scenario: Submitting a listing
- **WHEN** the person submits `https://people.example/alex-doe-paris`
- **THEN** a custom removal is created for `people.example` with status "finding contact"

### Requirement: Finding the site's privacy contact
brokerbane SHALL look for the site's privacy email address or opt-out form only on pages of the submitted site's own domain (its privacy policy, contact and opt-out pages), and SHALL show the person what it found and where.

#### Scenario: Privacy email found
- **WHEN** the site's privacy policy lists `privacy@people.example`
- **THEN** the custom removal shows that address with a link to the page it came from

#### Scenario: Nothing found
- **WHEN** no privacy contact is found on the site's own pages
- **THEN** the custom removal shows "needs you" and asks the person for an address or form

### Requirement: Safe fetching
Fetching a site's pages SHALL use plain GET requests without cookies or the person's details, SHALL refuse private, loopback and link-local addresses, and SHALL cap response size and the number of pages per site.

#### Scenario: Address on the local network
- **WHEN** a submitted address resolves to a private address on the person's home network
- **THEN** it is refused and nothing is fetched

### Requirement: Filed like any request
Once a contact is confirmed by the person, the site SHALL be added for that person and receive the same letter, deadline, reminders, reply handling and monitoring as a registered broker; a form-only site SHALL go to the forms list.

#### Scenario: Contact confirmed
- **WHEN** the person confirms `privacy@people.example`
- **THEN** a letter to that address is written and placed in the outbox, and the site appears in the broker overview with the source "added by you"
