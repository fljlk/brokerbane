## 1. Agent

- [x] 1.1 `agent.py`: 8,192 tokens per reply; an empty reply cut off for length asked again once with 16,000; still empty or empty without a cut, the run fails with a message
- [x] 1.2 Empty replies kept from before are left out of what the model is sent
- [x] 1.3 Tests: answered on the retry, never finds room, empty without a cut, kept empty reply not sent

## 2. Stop

- [x] 2.1 `cli.py`: uvicorn waits at most 5 seconds for open connections on shutdown
- [x] 2.2 Test: `serve` passes the shutdown wait
