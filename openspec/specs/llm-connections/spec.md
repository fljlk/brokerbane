# llm-connections Specification

## Purpose

Lets the person connect the language model that drives the agent through a standard API they already have, local or hosted, and know exactly what that provider will see.

## Requirements

### Requirement: Two standard API kinds
The service SHALL support a connection of kind `openai` (any endpoint implementing the OpenAI Chat Completions API with tool calling) and of kind `anthropic` (the Anthropic Messages API with tool use).

#### Scenario: OpenAI-compatible endpoint
- **WHEN** the person configures kind `openai` with base URL `http://ollama:11434/v1` and model `qwen3:14b`
- **THEN** agent turns are sent to `http://ollama:11434/v1/chat/completions` with the engine tools declared as functions

#### Scenario: Anthropic endpoint
- **WHEN** the person configures kind `anthropic` with an API key and a model name
- **THEN** agent turns are sent to the Anthropic Messages API with the engine tools declared as tools

### Requirement: Presets
The settings SHALL offer presets that fill in the kind and base URL for OpenAI, Anthropic, OpenRouter, Groq, Mistral, Together, Ollama, LM Studio and a custom OpenAI-compatible endpoint; the person SHALL be able to edit every filled-in value.

#### Scenario: Choosing the Ollama preset
- **WHEN** the person picks the Ollama preset
- **THEN** the kind is `openai`, the base URL is `http://localhost:11434/v1`, the API key is optional, and the model field is left for the person to fill

### Requirement: Connection test
The service SHALL let the person test a connection before saving it, by sending one short request that declares one tool, and SHALL report success, an authentication failure, an unreachable endpoint, an unknown model, or a model that cannot call tools.

#### Scenario: Wrong key
- **WHEN** the person tests a connection whose API key the provider rejects
- **THEN** the test reports an authentication failure in plain words and nothing is saved

#### Scenario: Model without tool calling
- **WHEN** the endpoint answers but rejects tool declarations
- **THEN** the test reports that this model cannot drive the agent

### Requirement: Data disclosure
The settings SHALL state, next to the connection, that the provider receives the person's name, email addresses, city and the text of broker replies the agent reads, and SHALL mark local endpoints (localhost, private network addresses) as keeping that data on the person's network.

#### Scenario: Hosted provider selected
- **WHEN** the base URL points to a public host
- **THEN** the settings show that the provider at that host will receive the listed details

### Requirement: No connection, no agent
When no connection is configured, the agent SHALL NOT start, and the dashboard and tasks that do not need the agent SHALL keep working.

#### Scenario: Chat without a connection
- **WHEN** the person sends a chat message and no connection is configured
- **THEN** the chat answers that a model must be connected first and links to the settings, and no request is made

#### Scenario: Engine task without a connection
- **WHEN** a scheduled engine routine runs and no connection is configured
- **THEN** the routine runs normally

### Requirement: Provider errors are survivable
A failed or timed-out provider request SHALL end the current agent run with a readable error and SHALL NOT lose the conversation or any engine change already made.

#### Scenario: Provider times out mid-run
- **WHEN** the provider does not answer within the configured timeout after two tool calls have already run
- **THEN** the run ends with a timeout error, the two tool results stay in the conversation, and the person can send a new message to continue
