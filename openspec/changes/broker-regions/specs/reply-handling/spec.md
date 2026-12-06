## ADDED Requirements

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
