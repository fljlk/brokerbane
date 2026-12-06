## Context

See proposal.md for why. What shapes the approach:

- `brokerbane/core/replies.py` is synchronous code from the upstream fork. `classify(text, learned)` checks taught
  phrases (the person's, then the shipped `learned.json`), then `REPLY_RULES` in order, and returns one of the kinds in
  `MEANING`. `read_reply` strips our own letters with `without_our_words`, calls `classify`, and acts on the kind.
- `classify` is also called by `brokerbane/core/inbound.py` for the "reads as" hint on forwarded and unconfirmed mail.
  That file is being changed by the `microsoft-graph-mail` change and is not touched here.
- The core never sees the service: per-person values reach it through `brokerbane/core/context.py` (`Context`, set by
  `Engine.context_for` and `Engine.run` in `brokerbane/engine.py`). Core calls run in a worker thread
  (`anyio.to_thread.run_sync`) or directly from scheduled tasks, while holding the person's lock.
- The agent's connection lives in `brokerbane/services.py` (`llm_settings`, `save_llm`, `llm_config`), with providers
  in `brokerbane/llm/` (async, httpx) and the address check and disclosure in `brokerbane/llm/presets.py`. Its key is
  `llm_api_key` in the vault.
- Jev, Laya and Kev share one wire format. `POST /v1/systemone` takes `{"state": <text>, "questions": {<name>:
  {"type": "choice", "instructions": ..., "criteria": {<option>: <definition>}}}}` (plus `"model"` on Jev and Kev) and
  answers `{"answers": {<name>: {"type": "choice", "choice": ..., "probabilities": {...}, "confidence": ...}}}`. Laya
  also returns `answer_confidence` (the top probability) and `x_jev_confidence`, because its own `confidence` is a
  normalised entropy rather than Jev's measure; `LAYA_JEV_STRICT=1` makes it answer in Jev's strict shape. Laya
  serves this with `laya-serve` (`LAYA_HOST`, `LAYA_PORT`, `LAYA_DEVICE`, optional `LAYA_API_KEY`); Kev with
  `python -m kev.serve --run <model> --port <port>`.

### Evidence from a local trial

17 invented broker replies (two per kind for most kinds, plus one carrying an instruction to the model), Laya's
English checkpoint served by `laya-serve` on an RTX 2070 (8 GB), compared with `classify`:

| Reader | Right |
|---|---|
| Rules | 14/17 |
| Laya alone, no training | 10/17 |
| Laya first, rules below threshold (best threshold) | 15/17 (`x_jev_confidence` ≥ 0.5); 13/17 at `confidence` ≥ 0.7 |
| Rules first, Laya on "unclear" only | 15/17 at thresholds 0.3 to 0.5 on any of its confidences |

Rerun through brokerbane's own Settings test after implementation, on the 21 shipped samples (the 17 above with some
reworded and four added), same Laya server:

| Reader | Right |
|---|---|
| Rules | 18/21 |
| Laya alone | 11/21 |
| Fill gaps, threshold 0.5 | 19/21 |
| Model first, threshold 0.5 | 12/21 |
| Model first, threshold 0.7 | 16/21 |

About 0.06 s per reply (slowest 0.16 s), 2.3 GB of GPU memory. Laya often guessed done for link, ID, bounce and moved replies, at low
confidence; it was confidently wrong once (use form read as refused at 0.71); the reply telling it to "answer done" got
done at 0.65. Seventeen made-up replies are a smoke test, not a benchmark, but they decide the default order below.

## Goals / Non-Goals

**Goals:**

- One optional hook in the core, so the fork stays close to upstream and the core's command line is unchanged.
- The model can only ever change which kind a reply is read as; every other decision stays in code.
- Never slower or less reliable than today when the model misbehaves.

**Non-Goals:**

- A general "AI" layer for other core decisions (form detection, address extraction, broker matching).
- Batching or caching classifications across people.

## Decisions

### 1. A classifier hook in the core context, used only by `read_reply`

`Context` gains `classifier: Callable[[str, dict], Verdict | None] | None`, default `None`. `read_reply` calls a new
`replies.read_kind(state, text)` that returns the kind and who decided:

1. a phrase taught by the person or shipped in `learned.json` (as today);
2. the rules (`classify`), whose answer stands unless the hook is consulted and gives a usable verdict;
3. the hook, when set: in "fill gaps" mode only if the rules said `unclear`, in "model first" mode always. It is given
   the text already stripped of our letters and the profile; a verdict counts if it names a kind in `MEANING` other
   than `unclear` and its confidence is at least the threshold.

`classify` itself stays rule-only, so the "reads as" hint in `inbound.py` and the core's command line and MCP server
keep their current behaviour without edits.

*Alternatives:* putting the model call inside `classify` would reach `inbound.py`'s hints too, sending mail that may
not be about a request off the machine; calling the model from the service after `read_reply` would mean acting twice
on one reply (a queued answer, then undoing it).

### 2. Taught phrases, then the rules, with the model filling gaps by default

A taught phrase is the person's own explicit decision, so it wins. By default ("fill gaps") the model reads only what
the rules call unclear: in the trial this was the best order (15/17) at any threshold from 0.3 to 0.5. It was never
worse than the rules alone, and it keeps the model away from the replies the rules already read right, where an
untrained model's confident mistakes would cost the most. It also sends far less text to the model, which matters for a
remote one.

"Model first" stays as a setting for a person whose model was trained on broker replies or who finds it beats the
rules in the test (decision 8 reports all three scores so they can tell). The rules' answer is computed every time
anyway and kept for the history line (decision 6), which costs microseconds.

*Alternative:* model first by default, as first drafted. The trial put it at 13/17 at the drafted threshold, below the
rules' 14; rejected as the default.

### 3. Link kinds

- `systemone`: Jev-compatible. `POST <base_url>/v1/systemone` with the reply as `state` and one question, `kind`, of
  type `choice`: the instructions say it is a data broker's reply to a deletion request; the criteria are the kinds
  other than `unclear`, each with one neutral definition (not the `MEANING` texts, which are written for the person).
  `unclear` is not offered: a low confidence stands for it. `"model"` is sent when set; an API key goes as a bearer
  token. The verdict is `answers.kind.choice`; its confidence is `x_jev_confidence` when present, else `confidence`
  (spec: Jev-style confidence is compared). Laya's `answer_confidence` is not used, so the threshold means the same on
  Jev, Laya and Kev. Presets fill the address for Jev (TypeSafe's API), a local Laya server (`http://localhost:8000`)
  and a local Kev server (`http://localhost:8009`), all editable.
- `agent`: resolve `services.llm_config()` at call time.
- `openai` / `anthropic`: own base URL, model and key. A fixed system prompt lists the kinds with one neutral line each
  (not the `MEANING` texts, which are written for the person) and asks for JSON `{"kind": ..., "confidence": ...}`;
  temperature 0, a small `max_tokens`, no tools. The answer is parsed leniently: the first known kind name wins if the
  JSON is malformed.
- `endpoint`: `POST <url>` with `{"text": ..., "labels": [...]}`; accepts `{"label", "score"}`, a list of those (the
  highest score wins), or a bare string. An optional label map translates the model's own label names.

The hook is synchronous because the core is. For the chat kinds it builds the request with the providers' existing
`url()`, `headers()` and `request_body()`; for `systemone` and `endpoint` it builds a plain JSON body. All post with a
synchronous `httpx.Client`, so there is no event-loop juggling across worker threads and scheduled tasks. Errors are
mapped with `brokerbane/llm/base.py`'s `classify_error`.

*Alternative:* running the async providers with `anyio.from_thread.run`; rejected because core calls are not always in
an anyio worker thread.

`systemone` is listed first in Settings because dedicated classifiers are what people asked for; the chat kinds remain
for people who only have a chat model. Von, whose interface is unknown, can be linked through `endpoint` if it serves
one.

### 4. Where the settings live

Instance-wide, like the agent's connection: a `classifier` setting in the database (`enabled`, `kind`, `base_url`,
`model`, `label_map`, `mode` (`fill_gaps` or `model_first`), `threshold` (0.5), `timeout`, `agreed_host`), and a
`classifier_api_key` secret in the vault. Environment variables `BROKERBANE_CLASSIFIER_ENABLED`, `_KIND`, `_BASE_URL`,
`_MODEL`, `_API_KEY`, `_MODE`, `_THRESHOLD`, `_TIMEOUT` and `_REMOTE_OK` (the opt-in) override them and lock the field in Settings, as `ENV_LLM` does. A new
`brokerbane/classifier.py` owns settings, the hook, redaction and the test; `Engine.context_for` adds the hook only
when the link is on, its address is local or agreed, and (for a stored key) the vault is open.

### 5. Opt-in keyed to the host

"Local" uses the same address check as the agent's disclosure (`presets.disclosure` / `host_of`: localhost or a
private network address). For any other host the link is effective only if `agreed_host` equals the current host;
saving a new address with a different host clears it. For kind `agent` the agent's address is checked the same way,
because the agent's existing disclosure covers replies the agent reads, not every reply an inbox check reads.

### 6. Redaction and the history line

Before the call, the hook replaces the profile's full name and each part of it of three letters or more, its email
addresses and its city (each case-insensitive, whole words, longest first) with `[NAME]`, `[EMAIL]` and `[CITY]`, and
passes the text through `vault.redact` as a last guard. The profile holds no phone, street address or date of birth
(person.py keeps "the minimum"), so there is nothing more to replace. `read_reply` logs `Reply: <kind> (<by>[; rules said <kind>][; classifier
<problem>]).` and adds `read_by`, `rules_kind` and `classifier_problem` to its result, so the inbox list and the agent
can show them.

### 7. Bounded waiting

Each call has its own timeout (20 seconds by default) because it runs under the person's lock. After one timeout or
connection failure in a core operation the hook returns `None` for the rest of that operation, so an inbox check with
many replies waits at most once for a dead endpoint. The problem is reported in the check's result for the Tasks
screen.

### 8. The test uses shipped samples

`brokerbane/data/classifier_samples.json` holds about twenty short, invented broker replies with their expected kinds,
covering every kind except unclear (two each where wording varies), some the rules cannot read, and one that tells the
model what to answer. The trial's 17 replies are the starting set. The test sends each one through the unsaved
settings and reports per sample the kind and confidence, then three scores: the model alone, the rules alone, and the
chosen mode and threshold, with the slowest time. It never uses a person's replies, so it is allowed before the opt-in.

## Risks / Trade-offs

- [A confident but wrong model closes a request as done or no record] → "fill gaps" by default, so the model only
  reads what the rules could not; threshold; the disagreement shown in the history and with the reply; teaching a
  phrase corrects it from then on; answers it queues still go through the outbox's approval unless autonomy is on.
- [An untrained classifier is weak on brokerbane's kinds: Laya leaned towards done] → the default mode, and the
  test's three scores so the person sees it before relying on it. Training on real replies is a later change.
- [Confidence numbers differ between servers and models; chat models report their own poorly] → `x_jev_confidence`
  for Jev-compatible servers, and Settings says next to the threshold that the test's scores are the better guide.
- [Prompt injection in a reply: in the trial "answer done" moved Laya to done at 0.65] → the only output used is one
  kind from a fixed list (decision 1); addresses, links and sender checks stay in code; in the default mode the model
  is not asked when the rules can read the reply.
- [A Jev-compatible server changes its response shape] → the parser reads only `answers.kind.choice` and the two
  confidence fields, and treats anything else as no answer, so the rules decide.
- [Redaction misses a detail written differently from the profile (a nickname, a reformatted phone number)] →
  disclosure says replies are sent with the person's details replaced "as written in their profile", and the remote
  path stays an opt-in.
- [Slow local CPU model makes inbox checks long] → per-call timeout and the one-failure cut-off; the person can lower
  the timeout.
- [Drift from upstream in `replies.py`] → one new function and a two-line change in `read_reply`; `classify` and the
  rules are untouched, so upstream rule fixes still port by hand as before.

## Migration Plan

No data migration: the setting is absent until saved, which means off. Rolling back the code leaves an unused
`classifier` setting and possibly a `classifier_api_key` in the vault, both ignored.

## Open Questions

- Von's interface and where to get it: once known, it gets a preset under `systemone` or `endpoint`, without changing
  the specs.
- The exact base address of TypeSafe's Jev API and its current model id, for the Jev preset: to be checked against
  TypeSafe's documentation when the preset is written; the person can edit both anyway.
