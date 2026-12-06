# Spec Delta

## Purpose

A person added to a household starts with the instance's full broker list, so their progress counts make sense from the first day.

## MODIFIED Requirements

### Requirement: People in an instance
An instance SHALL hold one or more people, up to 10, each with a display name; the instance SHALL start with one, and the signed-in operator SHALL be able to add, rename and remove people. A person added SHALL start with the instance's broker list.

#### Scenario: Adding a person
- **WHEN** the operator adds "Sam"
- **THEN** Sam has an empty profile, no requests and no tasks, and appears in the person switcher

#### Scenario: New person's progress
- **WHEN** the operator adds "Sam" to an instance whose list holds 520 brokers that can be written to
- **THEN** Sam's Overview shows 520 Not started
