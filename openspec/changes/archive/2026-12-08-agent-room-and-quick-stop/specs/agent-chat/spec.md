# Spec Delta

## Purpose

The agent always ends a turn with an answer or a reason, even when the model spends its reply on reasoning.

## ADDED Requirements

### Requirement: An empty reply is never a finished answer
When the model's reply has neither text nor a tool call, the run SHALL NOT end as done. A reply cut off for length SHALL be asked again once with more room; if it is still empty, or it was empty without being cut off, the run SHALL end as failed with a message the person can act on. Empty replies kept in a conversation SHALL NOT be sent to the model again.

#### Scenario: A reasoning model runs out of room once
- **WHEN** after a tool result the model's reply comes back empty and cut off, and the second try with more room answers
- **THEN** the person sees that answer and the run is done

#### Scenario: It never finds room
- **WHEN** both tries come back empty and cut off
- **THEN** the run ends as failed, saying the model ran out of room before answering and suggesting a model that does not reason first, and the person can ask again
