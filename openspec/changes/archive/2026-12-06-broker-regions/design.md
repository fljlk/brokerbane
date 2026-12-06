## Context

- The list is built in `brokerbane/core/registry.py`: `gather` reads the four US state registries (keys `ca-`, `or-`,
  `tx-`, `vt-`) and `read_more` the reviewed additions (`more-`, from `more_brokers.json`) and platforms (`app-`, from
  `platforms.json`); `usable` folds copies of one company (`same_as`) into one entry. The service keeps one instance
  list (`brokerbane/broker_list.py`) and merges it into each person's copy with `roster.take`, adding imported lists
  (`imp-`); people add brokers by hand (`me-`).
- Registry rows carry name, email, website and opt-out page only: no country, jurisdiction or law. A reviewed addition
  may carry `only`, a list of `laws.PLACES` keys, and `tracker.prepare`/`redraft` already refuse to write to a broker
  whose `only` excludes the person's place. Of the shipped list's 130 reviewed additions, 48 are `only: ["eu"]`.
- A person's location is `profile['place']`, a `laws.PLACES` key that the dashboard sets from the GeoNames country
  (`brokerbane/places.py` `law_for`: every EEA country is `eu`). The law the letters quote comes from it.
- Reply kinds come from `replies.REPLY_RULES` (first match wins) and the person's taught phrases. Today "only to
  residents", "not subject to" and "does not apply" fall under `refused`, so a "US residents only" reply gets an answer
  letter arguing the point. `reply-classifier-model` (open) builds its kind list from `MEANING`, so a new kind reaches it
  without a change there.
- `monitoring.bucket` maps request states to buckets; `insights.broker_overview` builds the Brokers screen rows;
  `api.overview` returns `monitoring.counts`.

## Goals / Non-Goals

**Goals:**
- One pure function answers "which places does this broker hold people of, and why", usable by the core's command line
  and by the service.
- One function answers "is this broker relevant to this person", used by every path that writes or chases.
- Nothing is invented: a region comes from where an entry was listed, its own domain, or a reviewed correction with
  evidence.

**Non-Goals:**
- Fetching privacy notices or any network call to decide regions.
- Changing the inbox reader (`core/inbound.py`).

## Decisions

1. **Regions use the place keys, plus `global`.** The person is located by place, the law by place, and `only` already
   uses places, so `regions` is a sorted list of `laws.PLACES` keys or `["global"]`. Country codes (as the request
   suggested) were considered: they would need a country for the person (the core stores a free-text country) and a
   country per broker that no source gives, and the GDPR makes any EEA broker relevant to any EEA resident anyway.
   `other` is a place like the others: a person in "anywhere else" gets `global` brokers and those listing `other`.

2. **Derivation order** (`regions.derive(key, broker, fixes)`), each step recording `regions_from`:
   1. a reviewed correction in `more_brokers.json` → `regions` (by broker key, with `evidence` URL and `checked`
      date; ignored without evidence) → `reviewed`;
   2. `only` on the entry → `evidence`;
   3. platforms (`app-`), hand-added (`me-`) → `global`, `listed`; imported (`imp-`) and anything unrecognised →
      `global`, `unknown` (written to as today: the operator chose the list and it says nothing about place);
   4. registry entries (`ca-`, `or-`, `tx-`, `vt-`) → `california`, `us_other` from `registry`, plus the places of a
      country domain on the website host or the privacy address (`domain`).
   Country domains: the 27 EU states, Norway, Iceland, Liechtenstein and `.eu` → `eu`; `.uk` → `uk`; `.ch` →
   `switzerland`; `.ca` → `quebec`, `canada_other`; `.au`, `.br`, `.mx`, `.za`, `.jp`, `.cl`, `.ar`, `.ec`, `.pe`, `.uy`,
   `.il`, `.in` → their place; `.co` only as `.com.co`. Generic-use domains (`.io`, `.ai`, `.co`, `.tv`, `.me`, ...) are
   simply absent from the table.
   Rationale for "US registry ⇒ US": these registries cover businesses selling data on that state's residents; many
   registrants also operate abroad, but the registry is no evidence of it. The domain signal catches the obvious
   foreign subsidiaries; the reviewed correction catches the rest with evidence (for example an Article 27 GDPR
   representative named in the privacy notice, which signals that the company targets people in the EU).
   Alternative considered: treating registry brokers as `global` unless proven US-only: that is today's behaviour and
   the problem being solved.

3. **Computed in `usable`, stored on the entry, derived on the fly as a fallback.** `usable` already reads the
   corrections and knows every copy of a company, so it stores `regions` (union over the company's copies, `global`
   absorbing the rest) and `regions_from` on each entry; the instance list and every person's copy get them on the next
   merge. `regions.of(key, broker)` returns the stored value or derives it, so copies made before the upgrade, imported
   lists and hand-added brokers work at once.

4. **Per-person choices live in the person's state**, `state['regions'] = {'all': bool, 'include': [keys],
   'out': {key: {'ref': ref, 'at': epoch}}}`, so the core's command line, the agent and the dashboard share them and
   each household member has their own. Relevance (`regions.relevant(state, key, broker)`): included → yes; marked out
   → no; `all` → yes; otherwise `global` or the person's place in the broker's regions. A mark on a company's copy also
   applies to the company it is one with (`same_as`).

5. **Where relevance applies.** `tracker.prepare` (new letters, form sheets and the re-request after `again_days`),
   `tracker.redraft`, and `tracker.chase` (no reminder, no complaint). `regions.sweep(state)` deletes unsent first
   letters and form sheets (`state` draft/form, never sent) to brokers that are not relevant, with their outbox items,
   as `skip` does; `prepare` calls it first and reports the count, and the region choices call it after a change.
   Reading replies and writing answers to them are untouched: a broker that writes back has engaged, and an ID or
   details demand still deserves the refusal letter.

6. **The reply kind `out_of_region`.** A rule placed after `bounced` and `done` (a deletion that also mentions
   California residents stays `done`) and before every other kind (so "we only hold US residents, so we have no
   records on you" is not `no_record`, and is never `refused`). Its patterns need both an exclusive word (only, solely,
   exclusively, limited to, outside) and a US place with a residents/consumers noun or a US law ("the CCPA applies only
   to California residents", "we only maintain information about U.S. residents", "our services are limited to
   residents of the United States", "we do not collect data on individuals outside the United States", "as you are not
   a California resident"). `read_reply` then:
   - person's place `california` or `us_other` → treated as `refused` (log says the reply was read as a refusal);
   - otherwise → request state `not_applicable`, waiting mail for the request cleared (as for `no_record`), broker
     marked out (and removed from `include`), meaning text explaining what happened and how to include it again.
   `not_applicable` is in `STATE_WORDS` ("only holds people elsewhere"), maps to Completed in every case, is never
   re-asked (`prepare` only re-asks `done` and `no_record`), and is not chased.

7. **Dashboard.** `insights.broker_overview` adds `regions`, `regions_label`, `regions_from`, `relevant`, `included`,
   `out_of_region` (with the request reference) to each row and a `region` filter (`relevant`, `outside`, empty for
   all). `monitoring.counts` leaves irrelevant brokers without a request out of Not started; `api.overview` adds
   `outside_region` (brokers not relevant, any status). A new `POST /api/p/{id}/brokers/regions` takes `{key,
   include}` or `{all}` and runs through the engine's per-person lock (`engine.region_choice`). The Brokers screen
   defaults the region filter to "Where you live", shows a Regions column ("EU", "US", "Everywhere" with a tooltip on
   the source), an Include/Set back button for rows outside the region, and an "every region" switch with its count;
   the Overview adds one line under the buckets.

## Non-US broker sources for reviewers

Found while preparing this change; none is imported. Each can be used to propose reviewed additions or `regions`
corrections, read on the company's own pages first, as `more_brokers.json` requires.

- **EDPB Support Pool of Experts, "Data Brokers Market Study"**, by Ruben d'Hauwers, commissioned by the Belgian
  supervisory authority, finalised November 2025, version 2 April 2026:
  https://www.edpb.europa.eu/system/files/2026-04/spe_databorkersmarketstudy_en.pdf . Section 3.1 lists brokers and data
  providers with a main establishment in Belgium by type (personal data brokers such as InfobelPro, TargetSearch and
  Sirius Insight; data pools such as Ads&Data, Freedelity and DPG Media DataLab; business data brokers). Belgium-only;
  its method (keyword search over company websites) is meant to be reused by other authorities.
- **Datenanfragen.de company database**, CC0-1.0, about 3,000 company records: https://github.com/datenanfragen/data .
  Each record has `relevant-countries` (EEA country codes, `gb`, `ch`, or `all`) and `categories` (including
  `addresses`, `ads`, `credit agency`), and `sources`. The best candidate for EU address brokers and their privacy
  contacts, and a ready-made country field that maps to our places (`gb` → `uk`, `ch` → `switzerland`, EEA → `eu`,
  `all` → `global`). Its records serve access requests and are of mixed quality (`tested`, `verified`, `imported`,
  `scraped`), so each still needs checking.
- **CNIL, "Courtiers en données" sanctions**: SOLOCAL MARKETING SERVICES, €900,000, 15 May 2025
  (https://www.cnil.fr/fr/sanction-de-900-000-euros-societe-solocal-marketing-services ; injunction closed on 17
  September 2026: https://www.cnil.fr/fr/cloture-injonction-solocal-marketing-services ); CALOGA, €80,000, 15 May 2025
  (https://www.cnil.fr/fr/sanction-de-80-000-euros-societe-caloga ); TAGADAMEDIA, €75,000, December 2023
  (https://cnil.fr/fr/courtiers-en-donnees-sanction-de-75-000-euros-lencontre-de-la-societe-tagadamedia ). French
  companies trading prospect data: candidates for a person in France. There is no official French register.
- **Privacy International**, GDPR complaints of 8 November 2018 to the CNIL, the ICO and the Irish DPC against
  Acxiom, Oracle, Criteo, Quantcast, Tapad, Equifax and Experian:
  https://privacyinternational.org/legal-action/challenge-hidden-data-ecosystem . Evidence that these companies process
  EU residents' data: candidates for `regions` corrections where their US registry entries are the same company.
- **noyb** complaints against the address brokers AZ Direct (Austria) and Acxiom with CRIF Bürgel (Germany):
  https://noyb.eu/en/node/625 and https://noyb.eu/node/1362 . AZ Direct and Acxiom Deutschland are already reviewed
  additions.

### What was added from them (read 2026-12-06)

The sources above, national regulators' decisions (Italian Garante, Spanish AEPD, ICO), and searches by country were
worked through region by region: France; Germany, Austria and Switzerland; Benelux and Ireland; southern Europe;
the Nordics and Baltics; central and eastern Europe; the UK and pan-European sellers. Every addition was read on the
company's own pages, as `more_brokers.json` requires.

- 92 reviewed additions: 72 for the EU only, 2 for Switzerland, 1 for Switzerland and the EU, 6 for the UK, 1 for
  the UK and the EU, and 10 that hold people anywhere (B2B contact databases, caller-ID apps).
- 33 `regions` corrections for US-registered companies whose own pages show EU or UK people in their data, such as a
  GDPR Article 27 representative or a European product, for example ZoomInfo, Cognism, Apollo, Lusha and Dun &
  Bradstreet. Experian and Equifax were not corrected: their European business is credit reporting, which this tool
  does not cover.
- 212 companies checked and not added, each with the reason, in `looked_at`. Sanctions screening (ComplyAdvantage,
  World-Check) is left out like credit reporting, and a news site under a publishing licence like any press.
- Thin coverage remains for Greece, Malta, Cyprus, the Baltics, Denmark, Norway and Austria, and for sites that
  refused automated reading.

## Risks / Trade-offs

- [A US-registered broker that does hold EU residents' data drops out for EU people] → the domain signal, reviewed
  corrections with evidence, "include" per broker and the "every region" switch; the Brokers screen lists them under
  "Outside where you live" so the choice is visible, never silent.
- [Silent US brokers already written to are no longer chased] → stated in the result of the first batch and on the
  Overview; their replies are still read, and including them restores chasing.
- [The rule reads a footer about California rights as out of region] → it needs an exclusive word and a US place
  together, runs after `done`, and the tests carry footer cases; a misread can be fixed by including the broker, and the
  phrase can be taught.
- [Upgrade sets aside many unsent letters at once (a person in France had 198)] → they are first letters never sent and
  are written again if the broker becomes relevant; the count is reported.
- [Two open changes edit `replies.py`] → this change adds a rule, a meaning and a branch in `read_reply`; it does not
  touch `classify`'s structure, so `reply-classifier-model`'s `read_kind` wraps it unchanged.

## Migration Plan

No data migration. The next list refresh or merge stores `regions` on every entry; until then they are derived on the
fly. `state['regions']` is created on first use. Rolling back leaves a harmless extra key in state and requests in
`not_applicable`, which an older version shows as an unknown state (In progress) until read again.
