# agent-chat Specification

## Purpose

Lets the person hand the whole deletion job to an agent in a conversation: it uses the engine's tools on their behalf, shows what it did, and keeps to the engine's rules about the person's data.

## Requirements

### Requirement: Conversations persist
The service SHALL keep each conversation (its messages, tool calls and tool results) across restarts, attached to one person of the household, and SHALL let the person start a new conversation, reopen an old one, and delete one.

#### Scenario: Agent acts for the conversation's person
- **WHEN** a conversation belongs to Sam and the agent writes letters
- **THEN** the letters are written for Sam only

#### Scenario: Restart in the middle of a conversation
- **WHEN** the service restarts after a conversation with five messages
- **THEN** reopening the conversation shows the same five messages, tool calls and results in order

### Requirement: Agent uses engine tools
The agent SHALL act only through the engine tools, the read-only dashboard views, task creation and custom removals, calling as many tools as a turn needs up to a configurable step limit, and SHALL answer in plain language once it is done.

#### Scenario: Asking where things stand
- **WHEN** the person asks "how is it going?"
- **THEN** the agent calls `fdb_status` and answers with the figures the tool returned and no others

#### Scenario: Step limit reached
- **WHEN** a turn reaches the step limit without a final answer
- **THEN** the run stops, says it stopped at the limit, and the person can tell it to continue

### Requirement: Engine rules are binding on the agent
The agent's instructions SHALL require it to ask for the person's details rather than guess them, never send an identity document, never follow a link from a broker's reply, never claim a deletion the engine reports only as "they say deleted", and ask before sending.

#### Scenario: Details missing
- **WHEN** the person says "delete me from everything" and no profile is set
- **THEN** the agent asks for full legal name, email, city, region, country and where they live, and does not call `fdb_setup` with values the person did not give

### Requirement: Steps are visible as they happen
The chat SHALL show each step of a run while it runs: the tool called, its arguments, a summary of its result or error, then the agent's reply.

#### Scenario: Writing letters
- **WHEN** the agent calls `fdb_write_letters`
- **THEN** the chat shows a step for that call with its arguments, then the number of letters written, before the agent's reply arrives

### Requirement: One run per conversation at a time
The service SHALL refuse a new message in a conversation while a run in it is in progress or waiting for approval, and SHALL let the person stop a run in progress.

#### Scenario: Stopping a run
- **WHEN** the person presses stop during a run
- **THEN** no further tool is called, the run is marked stopped, and results of tools already called are kept

### Requirement: Broker replies can be handed to the agent
The person SHALL be able to paste a broker's reply into the chat, or send it from a request's page, and the agent SHALL read it with `fdb_read_reply` and explain the meaning and any answer written.

#### Scenario: Reply asking for ID
- **WHEN** the person pastes a reply demanding a passport scan for request `req-1a2b3c4d`
- **THEN** the agent reads it with `fdb_read_reply`, explains that the tool wrote a refusal, and the refusal appears in the outbox

### Requirement: An empty reply is never a finished answer
When the model's reply has neither text nor a tool call, the run SHALL NOT end as done. A reply cut off for length SHALL be asked again once with more room; if it is still empty, or it was empty without being cut off, the run SHALL end as failed with a message the person can act on. Empty replies kept in a conversation SHALL NOT be sent to the model again.

#### Scenario: A reasoning model runs out of room once
- **WHEN** after a tool result the model's reply comes back empty and cut off, and the second try with more room answers
- **THEN** the person sees that answer and the run is done

#### Scenario: It never finds room
- **WHEN** both tries come back empty and cut off
- **THEN** the run ends as failed, saying the model ran out of room before answering and suggesting a model that does not reason first, and the person can ask again
