## 1. Broker list for the whole instance (broker-registry, household-profiles)

- [x] 1.1 Keep the registry list in `data/brokers/list.json`; refresh writes it once and records each source's count and date
- [x] 1.2 Merge the instance list into a person's engine state when the gateway loads it, keeping that person's skips, requests and hand-added brokers
- [x] 1.3 Give a newly created person the instance list; test that Sam's Not started equals the count of brokers that can be written to
- [x] 1.4 On upgrade, build the instance list from the union of every person's copy
- [x] 1.5 Add the Vermont registry reader and source entry (imported by hand) with a test on a sample file and a test that changed headings are refused
- [x] 1.6 Import CSV or JSON lists under a named source, with the merge, skipped-row count and "imported by you" marking; API and tests
- [x] 1.7 Sources panel on the Brokers screen (count, date, link or file name)

## 2. Place search (location-lookup)

- [x] 2.1 `scripts/build_places.py`: GeoNames cities1000, admin1 and country files to `brokerbane/data/places.sqlite` (FTS5), recording source and build date
- [x] 2.2 `places.py`: ranked search (prefix, then population) over names, ASCII names and alternate names, and countries and regions on their own
- [x] 2.3 The country and region to law table, with tests for France, California, Texas, Quebec, Ontario, the UK and an unmapped country
- [x] 2.4 `GET /api/places?q=`, at most 8 results
- [x] 2.5 Opt-in online lookup: setting, geocoder URL, rate limit of one a second, used only when local results are fewer than 3; tests with a fake geocoder
- [x] 2.6 Place field in the profile form: debounce, keyboard navigation (combobox pattern), free text, country fallback, law override, GeoNames credit
- [x] 2.7 Credit GeoNames in NOTICE and the README

## 3. Secret vault (secret-storage, engine-bridge)

- [x] 3.1 Add `cryptography`; the vault file format (version, scrypt parameters, salt, wrapped data key, AES-GCM entries with the name as associated data)
- [x] 3.2 Unlock at sign-in, lock now, lock at last sign-out, idle timeout, locked at start; key in a `bytearray` wiped on lock
- [x] 3.3 Re-wrap on password change; reset discards secrets, with the warning shown before the password is first set
- [x] 3.4 Migrate v1's plain `secrets.json` at the first sign-in and remove the plain file; test from a v1 fixture
- [x] 3.5 "Waiting for unlock" for tasks, tool calls and agent steps that need a secret; others run as usual
- [x] 3.6 Mark environment secrets "kept outside the vault" and warn when `BROKERBANE_PASSWORD` is set
- [x] 3.7 Hands-off mode per person: delete the mailbox credential, turn off automatic sending, send by hand only
- [x] 3.8 `brokerbane vault export --plain` for rolling back, with a confirmation prompt
- [x] 3.9 Tests: no plaintext in the file or the database, swapped entries fail, locked vault refuses reads, a restart locks it

## 4. Mailbox providers and sign-in (mailbox-connections, deletion-requests)

- [x] 4.1 `data/mail_providers.json` for Gmail, Outlook.com, Yahoo, AOL, iCloud, GMX and web.de, Proton and Tuta: domains, servers, sign-in, help links, sub-addressing, caps, throttle signals; move the core's `FREE_MAIL` into it
- [x] 4.2 Look up unknown providers in the Thunderbird database and through autoconfig, sending only the domain and only on request; tests with a fake server
- [x] 4.3 Microsoft device code flow (`BROKERBANE_MS_CLIENT_ID`, consumers endpoint, scopes), refresh token in the vault, access token refreshed in memory, "sign in again" on `invalid_grant`
- [x] 4.4 Core: an XOAUTH2 path in `outbound.smtp_send` and `inbound.inbox`; `check_sign_in` refuses only without a token; note in NOTICE
- [x] 4.5 Proton: Bridge host, ports and password, with certificate pinning on first use and a stop on change; SMTP token for custom domains
- [x] 4.6 Tuta and free Proton: send by hand only, with the explanation
- [x] 4.7 Connection test for the sending and reading servers with plain-word results, including Microsoft's "SMTP AUTH disabled"
- [x] 4.8 Mailbox section in Settings: provider picker, the sign-in method's steps, credential advice ranking, test
- [x] 4.9 Document the Entra app registration in the README (for the maintainer and for operators using their own)

## 5. Sending limits (send-pacing)

- [x] 5.1 Database migration: `send_log` and `mailbox_state`
- [x] 5.2 Rolling daily and weekly caps from the catalogue, the ceiling rule and halving during warm-up; settings API with validation
- [x] 5.3 Task runner sends one letter per tick at random gaps of 3 to 9 minutes; the core's 2-second sleep replaced by `limit=1` calls
- [x] 5.4 Recognise throttle signals in the core's send results; 48 h pause, caps halved for 7 days, Needs-you item with the provider's page
- [x] 5.5 Count letters marked sent by hand; confirmation past the cap in the outbox
- [x] 5.6 Pace display: counts, pause, next send time and expected finish date on the Overview and the Outbox
- [x] 5.7 Tests: cap reached, warm-up, by-hand counting, throttle back-off, ceiling refusal, letters unchanged

## 6. Inbox tracking (inbox-tracking, reply-handling)

- [x] 6.1 Core: read the chosen folders only, with `EXAMINE`; a missing folder is reported, not created
- [x] 6.2 Scheduled inbox check task (default every 6 hours), waiting for unlock when locked
- [x] 6.3 Reply-To sub-address where the provider supports it and the person turns it on
- [x] 6.4 Filter guidance per provider (Gmail search line, Outlook rule, iCloud, Yahoo, Proton, generic) with the domain list to copy
- [x] 6.5 Track a separate forwarding mailbox: replies forwarded by a filter count, replies forwarded by hand are listed for the person
- [x] 6.6 Tests with a fake IMAP server: folder scope, read-only, forwarded replies

## 7. Model connections (llm-connections)

- [x] 7.1 Presets: add Gemini, vLLM, llama.cpp and Jan; add the subscription note on Anthropic and OpenAI
- [x] 7.2 Disclosure worded from the address (local or public host)
- [x] 7.3 Model list from the endpoint, with free typing kept
- [x] 7.4 Local server discovery (localhost and the container host, known ports, 500 ms timeout, only when the list is opened)
- [x] 7.5 OpenRouter sign-in: PKCE S256, verifier kept 10 minutes, callback exchange, key in the vault, fallback to a pasted key; tests with a fake OpenRouter

## 8. Dashboard and documentation (dashboard-ui)

- [x] 8.1 Vault notice on every screen when locked, with unlock; vault section in Settings
- [x] 8.2 Settings layout for the new sections, following Hallmark (one primary action per section, four data states)
- [x] 8.3 README: protecting your mailbox (the threat table), providers and limits with sources, inbox tracking, Microsoft sign-in, place search credit
- [x] 8.4 Browser check at 375, 768 and 1280 px; sloplint clean; full test suite and ruff pass
