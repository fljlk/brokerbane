## Why

Almost all of the broker list comes from US state registries (California, Oregon, Texas, Vermont), and today every
registry broker is written to whoever the person is and wherever they live. A person in France sent 267 GDPR letters,
252 of them to companies known only from US registries, and many answered that they hold data on US (or California)
residents only. Those letters cost the person sending capacity, chasing and attention, and the reply is read as a
refusal and argued with. People want brokerbane to concentrate on the companies that can plausibly hold their data:
those operating where they live.

## What Changes

- Every broker on the list gets the **regions** whose people it holds: the place keys the letters already use
  (`eu`, `uk`, `california`, `us_other`, ...), or `global`. They are derived from where the entry comes from (a US
  state registry means US residents), from the evidence-backed `only` of reviewed additions, and from the country
  domain of the broker's own website or privacy address (a registry broker at `.de` also holds people in the EU).
  A reviewed `regions` correction in `more_brokers.json`, with evidence (for instance a GDPR Article 27
  representative named in the broker's privacy notice), overrides what is derived. Platforms, imported lists and
  brokers added by hand stay `global`.
- By default a person is **written to, chased and asked again only by brokers relevant to where they live** (the
  profile's place). A broker outside it is not written to; an unsent first letter to it is set aside; an open request
  to it gets no reminder and no complaint. Replies from it are still read and acted on.
- The person can **include** a broker outside their region, or switch on "every region" to write to all of them as
  before. Including a broker undoes an out-of-region mark.
- A new reply kind, **out of region**, for replies such as "we only hold data on US residents" or "the CCPA applies to
  California residents only". For a person living outside the US it closes the request as **not applicable** (counted
  as Completed, never Monitoring, never asked again) and marks that broker as out of region for this person. For a
  person in the US it is read as a refusal, as today.
- **Dashboard**: the Brokers screen shows where each broker holds people and why, filters by "where you live",
  "outside where you live" and "every region", and lets the person include or set back a broker and switch "every
  region" on or off. The Overview counts only relevant brokers as Not started and says how many are outside the
  person's region.
- The design cites the non-US broker sources found (EDPB-commissioned market study, Datenanfragen.de's CC0 company
  database, CNIL sanctions, Privacy International and noyb complaints) as places to review new entries from. No entry is
  added without being read on the company's own pages.

### Out of scope

- Country-level relevance inside a region (an Italian address broker is still relevant to a person in France: the GDPR
  applies EEA-wide). Regions use the place keys the letters already use.
- Fetching brokers' privacy notices to detect a GDPR representative automatically, and importing the Datenanfragen or
  any other list wholesale; those sources are cited for reviewers.
- New broker entries; the existing reviewed additions already include 48 EU brokers.
- Re-reading replies already recorded, and changing how the inbox finds mail (`brokerbane/core/inbound.py` is untouched).
- A new agent tool: the agent sees regions through the existing broker search and status tools.

## Capabilities

### New Capabilities

- `broker-regions`: the regions each broker holds people of, how they are derived and overridden, which brokers are
  relevant to a person, the person's choice to include brokers or every region, and what is not written to or chased.

### Modified Capabilities

- `reply-handling`: a new requirement for out-of-region replies (the existing "Replies are classified" requirement is
  being modified by `reply-classifier-model`, so the new kind is added as its own requirement).
- `removal-monitoring`: a new requirement: a request closed as not applicable is always Completed and never asked again.
- `dashboard-ui`: the Brokers screen shows and filters by region and offers include and "every region"; the Overview
  counts Not started only for relevant brokers and shows the number outside the person's region.

## Impact

- New `brokerbane/core/regions.py` (derivation, relevance, choices, sweep of unsent letters).
- `brokerbane/core/registry.py` (`usable` stores `regions` and `regions_from` per company, union across copies;
  reviewed `regions` corrections), `brokerbane/core/data/more_brokers.json` (empty `regions` section and its rules
  in `about`).
- `brokerbane/core/tracker.py` (`prepare`, `redraft`, `chase`, state words), `brokerbane/core/replies.py` (new rule,
  meaning and handling), `brokerbane/core/roster.py` (region in broker search).
- `brokerbane/monitoring.py` (bucket, counts), `brokerbane/insights.py` (region fields and filter),
  `brokerbane/engine.py` (region choices), `brokerbane/api.py` (filter, choice route), `brokerbane/reports.py` and
  `web/assets/js/screens/removals.js` (state words), `web/assets/js/screens/brokers.js` and `overview.js`.
- No new dependency. Existing per-person copies get `regions` at the next list merge; until then they are derived on
  the fly. First upgrade effect for a person outside the US: unsent first letters to US-only brokers are set aside and
  silent US-only requests are no longer chased.
