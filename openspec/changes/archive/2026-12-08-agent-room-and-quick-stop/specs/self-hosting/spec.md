# Spec Delta

## Purpose

Stopping or restarting the service is quick, whatever the dashboard tabs left open.

## ADDED Requirements

### Requirement: A stop does not wait on open dashboards
When the service is stopped, it SHALL wait at most a few seconds for open connections, including a dashboard's live updates stream, before closing them and exiting.

#### Scenario: Stop with a dashboard open
- **WHEN** the service is stopped while a dashboard tab is open
- **THEN** it exits within a few seconds instead of waiting until the service manager kills it
