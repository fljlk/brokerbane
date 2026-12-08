# Agent replies that run out of room, and a stop that does not hang

## Why

On a StartOS server two faults showed:

- With a model that reasons before it answers, the agent went silent after reading tool results. Each reply had room for
  2,048 tokens; after a long tool result the model spent all of it on reasoning, sent back nothing, and the run was
  marked done, so the person saw no answer and no error.
- Every stop or restart hung on "Waiting for connections to close" while a dashboard tab was open, because the tab keeps
  the live updates stream open, until the service manager killed the process 60 seconds later.

## What Changes

- A reply gets room for 8,192 tokens. A reply that comes back empty because it was cut off is asked again once with
  16,000; if it is still empty, the run ends with a message saying the model ran out of room and what to do. An empty
  answer is never "done".
- An empty reply kept from before is not sent back to the model.
- A stop waits at most 5 seconds for open connections, then closes them.

## Capabilities

### Modified Capabilities

- `agent-chat`: a run never ends silently on an empty reply.
- `self-hosting`: a stop is quick even with a dashboard open.

## Impact

- `brokerbane/agent.py`, `brokerbane/cli.py`, `tests/fakes.py`, `tests/test_agent_tasks.py`, `tests/test_cli.py`.
