# instance-access Specification

## Purpose

Keeps an instance, which holds a person's identity, letters and mailbox password, closed to everyone but that person, including on a home network or over Tor.

## Requirements

### Requirement: One password per instance
An instance SHALL be protected by one password, taken from the `BROKERBANE_PASSWORD` environment variable when set, otherwise chosen by the person on first visit; the stored form SHALL be a salted, slow hash.

#### Scenario: First visit without a configured password
- **WHEN** the first visitor opens a new instance and `BROKERBANE_PASSWORD` is not set
- **THEN** the only screen is "choose a password" (at least 12 characters), and every other route is refused until it is set

#### Scenario: Password from the environment
- **WHEN** `BROKERBANE_PASSWORD` is set
- **THEN** that password signs in, and the dashboard cannot change it

### Requirement: Every route but sign-in requires a session
Every API route and dashboard screen except sign-in, first-run setup, static assets and the health check SHALL refuse requests without a valid session.

#### Scenario: API without a session
- **WHEN** a request to `/api/requests` carries no session
- **THEN** it is answered 401 and reveals no data

### Requirement: Sessions
Signing in SHALL set an HTTP-only, SameSite=Strict session cookie that expires after 30 days or on sign-out; changing the password SHALL end every other session.

#### Scenario: Sign out
- **WHEN** the person signs out
- **THEN** the session cookie no longer works

### Requirement: Cross-site protection
Every state-changing API request SHALL carry a header that a cross-site form cannot set, and requests without it SHALL be refused.

#### Scenario: Forged form post
- **WHEN** another site submits a form to `/api/tasks/run`
- **THEN** the request is refused and nothing runs

### Requirement: Sign-in throttling
After five failed sign-ins from one address within ten minutes, further attempts from it SHALL be refused for ten minutes.

#### Scenario: Guessing
- **WHEN** an address fails to sign in five times in a minute
- **THEN** its sixth attempt is refused with a "try again later" message even with the right password
