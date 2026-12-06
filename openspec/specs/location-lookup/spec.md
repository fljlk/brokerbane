# location-lookup Specification

## Purpose

Lets a person say where they live by typing into one box and picking a suggestion, offline, so the city, region, country and the law their letters quote are filled in correctly.

## Requirements

### Requirement: Type-ahead place search
The profile form SHALL offer one place field that suggests up to 8 places as the person types, matching cities, regions and countries by name, ASCII name or alternate name, ranked by how well the start of the name matches and then by population.

#### Scenario: Typing a city
- **WHEN** the person types "lyo"
- **THEN** "Lyon, Auvergne-Rhône-Alpes, France" is among the suggestions

#### Scenario: Name in another language
- **WHEN** the person types "münchen"
- **THEN** "Munich, Bavaria, Germany" is suggested first, before towns whose names start with "München"

#### Scenario: Region without a city
- **WHEN** the person types "quebec" and picks the province
- **THEN** the region and country are set and the city is left for the person to type

### Requirement: Search stays on the instance
Place suggestions SHALL come from a gazetteer bundled with brokerbane and searched by the server. The browser SHALL NOT contact any outside service for them.

#### Scenario: No internet
- **WHEN** the instance has no internet access and the person types "port"
- **THEN** suggestions still appear

### Requirement: Picking a place fills the profile and the law
Choosing a suggestion SHALL set the city, region and country, and SHALL set where-you-live (the law) from the country and region. The person SHALL be able to change the law by hand afterwards.

#### Scenario: A place in France
- **WHEN** the person picks "Lyon, Auvergne-Rhône-Alpes, France"
- **THEN** the law is set to the GDPR (`eu`)

#### Scenario: A place in California
- **WHEN** the person picks "Oakland, California, United States"
- **THEN** the law is set to the CCPA (`california`)

#### Scenario: A US place outside California
- **WHEN** the person picks "Austin, Texas, United States"
- **THEN** the law is set to `us_other`

### Requirement: Anything can be typed
The person SHALL be able to keep a city that matches no suggestion. The form SHALL then ask for the country from a list, so the law can still be worked out.

#### Scenario: A hamlet not in the gazetteer
- **WHEN** the person types "Le Petit Hameau", picks no suggestion and chooses France as the country
- **THEN** the profile is saved with that city, France and the GDPR

### Requirement: Online lookup only by choice
An online lookup for places missing from the gazetteer SHALL be off by default. When the operator enables it, the server SHALL query the configured geocoder (Photon by default, never Nominatim's public server), at most once a second for the instance, only after 3 characters, and only when the bundled search finds fewer than 3 places. Settings SHALL state that the typed text goes to that service.

#### Scenario: Lookup off
- **WHEN** online lookup is off and the bundled search finds nothing
- **THEN** no request leaves the instance and the person can keep what they typed

#### Scenario: Lookup on
- **WHEN** online lookup is on and the bundled search finds one place for "Saint-Martin-de"
- **THEN** the server asks the configured geocoder once and adds its places, marked as found online

### Requirement: Gazetteer credit
The gazetteer's source (GeoNames, CC BY 4.0) and its build date SHALL be credited in NOTICE, the README and under the place field.

#### Scenario: Credit shown
- **WHEN** the profile form is shown
- **THEN** a line under the place field credits GeoNames
