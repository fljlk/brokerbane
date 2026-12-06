## ADDED Requirements

### Requirement: Reply classifier on the Model page
Settings → Model SHALL edit the instance's reply classifier link below the agent's model connection: on or off, kind, address, model, API key, label map, when the model is asked, threshold, timeout, the opt-in for a public host, the test and the data disclosure.

#### Scenario: Opening the Model page
- **WHEN** the person opens Settings → Model on an instance that never linked a classifier
- **THEN** the reply classifier link appears below the agent's model connection, switched off, with its own disclosure worded from its address

#### Scenario: Public address entered
- **WHEN** the person enters a public address for the classifier
- **THEN** an opt-in checkbox naming that host appears, unticked, and the link shows as off until it is ticked and saved

#### Scenario: Value set in the environment
- **WHEN** the classifier's address is set by environment variable
- **THEN** the address field is shown locked, with the reason
