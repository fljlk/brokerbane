# Tasks

## 1. broker-regions: deriving regions

- [x] 1.1 Create `brokerbane/core/regions.py` with the country-domain table and `derive(key, broker, fixes)` returning `(regions, regions_from)` in the order reviewed correction → `only` → platform/hand-added/imported → registry plus domain; verify with unit tests for each source, a `.de` registry broker, a `.io` one, `.com.co`, and a correction without evidence being ignored
- [x] 1.2 Add `of(key, broker)` (stored value or derived) and a short label (`EU`, `US`, `Everywhere`, place names); verify with tests that an entry without `regions` is derived on the fly
- [x] 1.3 Make `registry.usable` store `regions` and `regions_from` on each kept company, as the union over its copies with `global` absorbing the rest, and read reviewed `regions` corrections from `more_brokers.json`; add an empty `regions` section and its rule to the file's `about`; verify with a registry test (same company in Oregon and the reviewed list) and the existing broker-list tests

## 2. broker-regions: relevance and choices

- [x] 2.1 Add `relevant(state, key, broker)` with the include / out / all / place rules (marks follow `same_as`); verify with tests for a person in `eu`, `california` and `other`
- [x] 2.2 Add `choose(state, key=None, include=None, all=None)` and `sweep(state)` (deletes unsent first letters and form sheets to irrelevant brokers and their outbox items, returns the count); verify with tests that include clears an out mark and setting back sweeps the letter
- [x] 2.3 Use relevance in `tracker.prepare` (sweep first, report the count), `tracker.redraft` and `tracker.chase`; verify with tests that a person in France gets letters only for EU/global brokers, that a silent US request gets no reminder or complaint, and that a US person is unaffected
- [x] 2.4 Show the region and relevance in `roster.find_brokers` results; verify with a test

## 3. reply-handling: out-of-region replies

- [x] 3.1 Add the `out_of_region` rule after `done` and its meaning in `brokerbane/core/replies.py`; verify with tests for US-residents-only, CCPA-only, "outside the United States" and "not a California resident" wordings, and footer cases that stay `done`, `received` or `refused`
- [x] 3.2 Handle it in `read_reply`: a US place reads it as `refused`; otherwise state `not_applicable`, waiting mail cleared, broker marked out; verify with tests for a person in `eu` (closed, marked, not re-asked by `prepare`) and in `us_other` (answer written)
- [x] 3.3 Add `not_applicable` to `tracker.STATE_WORDS`, `reports.REPLY_WORDS` and the removals screen's state words; verify that `status` counts it and a teach of the new kind works

## 4. removal-monitoring and service

- [x] 4.1 Map `not_applicable` to Completed in `monitoring.bucket` regardless of the cycle, and leave irrelevant brokers without a request out of Not started in `monitoring.counts`; verify with tests
- [x] 4.2 Add region fields and the `region` filter to `insights.broker_overview`, `outside_region` to the overview response, and `engine.region_choice` with `POST /api/p/{id}/brokers/regions`; verify with API tests (filter, include, every region, unknown broker 404)

## 5. dashboard-ui

- [x] 5.1 Brokers screen: region filter defaulting to "Where you live", Regions column with its source, Include / Set back button, "every region" switch with explanation; verify in the browser preview, by keyboard and at 375px wide
- [x] 5.2 Overview: a line under the buckets with the number of brokers outside the person's region, linking to the Brokers screen filtered to them; verify in the browser preview

## 6. Integration

- [x] 6.1 Run `openspec validate broker-regions --strict`, the full test suite and `ruff check .`
- [x] 6.2 Document regions, the include choice and the out-of-region reply in `README.md`

## Workflow follow-up

- Archive after review; `reply-classifier-model` also modifies `reply-handling`, so archive in either order (this change only adds a requirement).
