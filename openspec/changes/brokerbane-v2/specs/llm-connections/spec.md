# Spec Delta

## Purpose

Makes connecting a model easier, local or hosted: sign in where the provider allows it, pick a model from a list, find local servers, and see plainly what leaves the network.

## MODIFIED Requirements

### Requirement: Presets
The settings SHALL offer presets that fill in the kind and base URL for:

- OpenAI;
- Anthropic;
- Google Gemini (its OpenAI-compatible endpoint);
- OpenRouter;
- Groq;
- Mistral;
- Together;
- Ollama;
- LM Studio;
- vLLM;
- llama.cpp;
- Jan;
- a custom OpenAI-compatible endpoint.

The person SHALL be able to edit every filled-in value. The Anthropic and OpenAI presets SHALL state that a Claude or ChatGPT subscription cannot be used, only an API key.

#### Scenario: Choosing the Ollama preset
- **WHEN** the person picks the Ollama preset
- **THEN** the kind is `openai`, the base URL is `http://localhost:11434/v1`, the API key is optional, and the model field is left for the person to fill

#### Scenario: Choosing the Gemini preset
- **WHEN** the person picks the Google Gemini preset
- **THEN** the kind is `openai` and the base URL is `https://generativelanguage.googleapis.com/v1beta/openai/`, and an API key is asked for

### Requirement: Data disclosure
The settings SHALL state, next to the connection, what the provider receives, worded from the connection's address and never from the preset's name:

- for a public host, that the provider at that host receives the person's name, email addresses, city and the text of broker replies the agent reads;
- for a local address (localhost or a private network address), that the model runs on the person's network and those details stay there.

#### Scenario: Hosted provider selected
- **WHEN** the base URL points to a public host
- **THEN** the settings name that host and list the details it will receive

#### Scenario: Local model selected
- **WHEN** the base URL points to a machine on the private network on port 11434
- **THEN** the settings say the model runs on the person's network and their details stay there

## ADDED Requirements

### Requirement: Sign in with OpenRouter
The person SHALL be able to connect OpenRouter by signing in, through OpenRouter's OAuth flow with PKCE (S256). The key it returns is stored in the vault, and the person can revoke it from their OpenRouter account. If OpenRouter refuses the instance's callback address, Settings SHALL say so and offer to paste a key instead.

#### Scenario: Signing in
- **WHEN** the person presses "Sign in with OpenRouter" and approves on OpenRouter's page
- **THEN** they return to Settings with the OpenRouter preset connected and a key stored, never shown

#### Scenario: Verifier missing
- **WHEN** a callback arrives with a code but no matching verifier from the last 10 minutes
- **THEN** no key is requested and Settings asks the person to start again

### Requirement: Models listed by the endpoint
After the address and key are filled in, the model field SHALL offer the models the endpoint lists. Typing a name not listed SHALL remain possible.

#### Scenario: Ollama models
- **WHEN** the Ollama preset is chosen and the server lists `qwen3:14b` and `llama3.1:8b`
- **THEN** both are offered in the model field

### Requirement: Finding local servers
When the person opens the model list, the service SHALL look for known local servers. It tries Ollama, LM Studio, vLLM, llama.cpp and Jan on their usual ports, on localhost and, inside a container, on the host. It sends one short request to each with a timeout of half a second and offers the servers that answer.

#### Scenario: Ollama running on the host
- **WHEN** brokerbane runs in Docker and Ollama answers on the host's port 11434
- **THEN** Settings offers "Ollama on this computer" with its models
