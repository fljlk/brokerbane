## ADDED Requirements

### Requirement: Not applicable requests are Completed
A request closed as not applicable, because the broker answered that it holds only people of another region, SHALL put the broker in Completed whether the re-request cycle is on or off, with "only holds people elsewhere" beside it. It SHALL have no next request date and SHALL never be asked again by the cycle.

#### Scenario: Broker holds only US residents, cycle on
- **WHEN** a broker answered that it holds only US residents, the request was closed as not applicable, and the cycle is on
- **THEN** it shows as Completed with "only holds people elsewhere" beside it, and has no next request date

#### Scenario: Interval passed
- **WHEN** the re-request interval has passed since that request
- **THEN** the next batch of letters does not include that broker
