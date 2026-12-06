## Why

Broker replies are read by keyword rules and the phrases people taught (`brokerbane/core/replies.py`). The rules are
precise on the wording they know, but every new template a broker adopts lands as "unclear" until someone teaches it.
People asked to point brokerbane at a text-classification model they already run or rent, "such as jev, laya, kev,
von, either hosted locally or remotely", and have it read the mail.

Those are dedicated classification models, not chat models: they take a text and a question with a fixed set of
answers, and return one answer with probabilities, without generating text. Jev (TypeSafe) is a hosted API. Laya
(open weights, Apache-2.0, about 421M parameters) and Kev (open source, built on Qwen 3.5) run locally and serve the
same `POST /v1/systemone` interface as Jev. Von is described as a small (395M) encoder model for local use; its
interface was not found. One link kind for that interface covers all three that are known.

A trial on 17 invented broker replies, with Laya served on a consumer GPU (RTX 2070, 8 GB), shaped this proposal.
Laya answered in about 0.06 s per reply. Without training, it read 10 replies right where the rules read 14, and it
was confidently wrong once (a "use our form" reply read as refused at 0.71). Asked only for the replies the rules
could not read, it lifted the total to 15. So the model is used to fill the rules' gaps by default, not to override
them.

## What Changes

- A new, optional **reply classifier** link in Settings → Model, separate from the agent's model connection, off by
  default. It points at a local endpoint (a Laya or Kev server, Ollama, any HTTP server on the person's network) or a
  remote one (Jev, a hosted endpoint) with an API key kept in the vault.
- Link kinds:
  - a **Jev-compatible classifier** (`POST /v1/systemone`), asked one choice question whose options are the reply kinds,
    each with a short definition; this covers Jev, Laya and Kev;
  - a plain classification endpoint (`text` and `labels` in, `label` and `score` out), whose own label names can be
    mapped onto brokerbane's;
  - an OpenAI-compatible chat endpoint or the Anthropic Messages API, asked for one label from a fixed list, or the
    agent's own model connection reused.
- **When the model is asked** is a setting. By default the model only reads replies the rules call unclear
  ("fill gaps"). The person can switch to "model first", where the rules decide only when the model is unsure. Phrases
  the person taught win in both.
- A **confidence threshold**, 0.5 by default, below which the model's answer is set aside. For a Jev-compatible answer
  it is compared with the Jev-style confidence (`x_jev_confidence`) when the server gives one, else `confidence`, so
  the same number means the same thing on Jev, Laya and Kev.
- The rules stay as the fallback and the model is never needed: when the link is off, unreachable, slow, locked behind
  the vault, answers with something that is not a known kind, or is below the threshold, the rules' answer stands.
  Inbox checks never fail because of the model.
- Every reply records who decided (taught phrase, model or rules) and, when the model and the rules disagree, both
  answers, so the person can see it and correct it by teaching.
- Before any reply text goes to the model, the person's own details as written in their profile (name, email
  addresses, city; the profile holds nothing more) are replaced by placeholders, and secrets are never included.
- Sending reply text to a model at a public address is an explicit opt-in, worded from the address like the agent's
  disclosure. A local or private-network address needs no opt-in. Without the opt-in a remote link stays off.
- A link test that classifies shipped sample replies (no personal data) and reports, per sample, the kind given and its
  confidence, how many were right, how many the rules got, and the slowest answer.
- Environment variables to configure the link without the dashboard (StartOS).

### Out of scope

- Bundling, downloading or running a classifier model: the person runs the server (for example `laya-serve` or Kev's
  server) or rents the API. The image stays one service with no model inside.
- Training or fine-tuning a model on the person's replies or taught phrases (Laya ships a trainer; a later change can
  use it), and recommending a particular model.
- A dedicated kind for Von until its interface is known; it can be linked through the plain classification endpoint
  if it serves one.
- Using the model for anything other than choosing the kind of a reply: it never writes answers, picks addresses or
  links, or decides whether a reply is from the broker. The sender, domain and reference checks stay in code.
- Classifying mail that is not acted on: forwarded-by-hand and unconfirmed messages keep the rules' "reads as" hint,
  so mail that may not be about a request never leaves the machine.
- Re-reading replies already recorded, and new reply kinds.
- The core's own command line and MCP server outside the service: they keep the rules only.

## Capabilities

### New Capabilities

- `reply-classifier`: linking an optional classification model (local or remote), its kinds including the
  Jev-compatible interface, when it is asked, privacy opt-in and redaction, confidence threshold, fallback to the
  rules, connection test and environment configuration.

### Modified Capabilities

- `reply-handling`: replies are classified by taught phrases, then the rules, with the linked model filling the
  rules' gaps (or, if the person chooses, going before them); each reply records which one decided.
- `dashboard-ui`: Settings → Model edits the reply classifier link below the agent's model connection (a new
  requirement; the Settings screen requirement itself is unchanged).

## Impact

- New `brokerbane/classifier.py` (link settings, kinds, redaction, test) and `brokerbane/data/classifier_samples.json`;
  small changes in `brokerbane/core/replies.py` and `brokerbane/core/context.py` (a classifier hook the service fills),
  `brokerbane/engine.py` (passing the hook), `brokerbane/services.py`, `brokerbane/api.py` or a new
  `brokerbane/api_classifier.py`, `brokerbane/vault.py` (one more secret), `brokerbane/config.py`, and the Model
  section of `web/assets/js/screens/settings.js`.
- Reuses the providers in `brokerbane/llm/` and the address check in `brokerbane/llm/presets.py`; no new dependency
  (the Jev-compatible kind is a plain JSON POST with httpx).
- `brokerbane/core/inbound.py` is not changed: it reaches the model only through `read_reply`.
- No change for people who leave the link off.
