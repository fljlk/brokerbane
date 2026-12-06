# Design

## Context

The motivation is in proposal.md. These facts about v1 and the outside world shape the design.

**v1 as it stands:**

- **The broker list is per person.** It lives in each person's `people/<id>/engine/state.json` (`state['brokers']`) and is filled only by `roster.load_brokers` when that person refreshes. A person added later starts with `{}`, which is why Sam shows 0 Not started.
- **Secrets are plain JSON.** `vault.SecretStore` keeps them in `secrets.json` with mode 0600, which is safe against other users on the host but not against anyone who can read the file, a backup or a disk image.
- **Outlook is refused.** `core/outbound.check_sign_in` turns Outlook.com away because Microsoft dropped basic authentication, app passwords included, for every Outlook account on 16 September 2024. Only OAuth2 (XOAUTH2) works. Some newer Outlook.com mailboxes report SMTP AUTH disabled even with OAuth, which cannot be fixed on our side.
- **The core paces with a fixed pause.** It sleeps 2 seconds between messages and has no daily cap.
- **Sending by hand is invisible.** The person sends from their own mail app, and brokerbane only learns of it when they press "Mark sent".

**Mail providers** (researched 5 December 2026; vendor-published figures where they exist, otherwise reported ones):

| Provider | Sign-in for SMTP and IMAP | Published or reported limit |
|---|---|---|
| Gmail | app password (needs 2-Step Verification) | 500 recipients a rolling 24 h, shared across web, SMTP and API; 100 recipients per SMTP message |
| Outlook.com, Hotmail, Live | OAuth2 only | 5,000 recipients a day with a Microsoft 365 subscription, of which 1,000 may be new; lower and unpublished for free and new accounts; blocks on patterns of similar mail regardless of count |
| Yahoo, AOL | app password | not published; about 500 a day reported |
| iCloud | app-specific password | Apple: 1,000 messages and 1,000 recipients a day |
| Proton | Bridge (paid plans, on the person's computer) or SMTP token (paid plan with a custom domain) | free: 150 a day, 50 an hour, no SMTP; paid: not published |
| Tuta | none: no IMAP, SMTP or bridge, by design | not published |
| GMX | password, or app password with two-step sign-in | not published |

**Geocoding:** Nominatim's public usage policy forbids client-side autocomplete and asks for at most one request a second. Photon (komoot) is built for search-as-you-type but has no published fair-use terms. GeoNames dumps are CC BY 4.0: `cities1000` covers about 140k places with a population over 1,000, or administrative seats, with country, admin1 and alternate names.

**Model sign-in:**

- OpenRouter documents an OAuth PKCE flow that returns a user-controlled API key and needs no client registration.
- Anthropic's consumer terms (updated 19 February 2026) forbid using Free, Pro or Max OAuth tokens in any third-party product.
- No other provider in our presets offers a sign-in for third-party API use, so keys stay.

## Goals / Non-Goals

**Goals:**

- Set up where the person lives correctly in one field, offline.
- Send from the providers people actually use, within limits that keep the mailbox alive.
- Make the mailbox credential useless to anyone who gets a copy of the data folder. Offer one mode where the server never holds it.
- Move requests forward from replies without brokerbane reading the person's whole inbox.
- Give everyone in the household the full broker list from the start.

**Non-Goals:**

- Protecting secrets against an attacker who controls the running process while the vault is unlocked.
- Getting round provider anti-spam systems.
- Gmail OAuth, Tuta automation, or running Proton Bridge.

## Decisions

### 1. Places: a bundled gazetteer searched on the server

`scripts/build_places.py` turns GeoNames `cities1000.txt`, `admin1CodesASCII.txt` and `countryInfo.txt` into `brokerbane/data/places.sqlite`. It holds an FTS5 table over name, ASCII name and alternate names, ranked by prefix match and then population, plus the countries and regions themselves, so "Bavaria", "Quebec" or "France" can be picked without a city. The build is reproducible, and its date and source are recorded in the file.

`GET /api/places?q=` returns up to 8 suggestions. Each suggestion carries:

- the city, region and country as display names;
- the ISO country code and region code;
- the law key it maps to.

The browser debounces input by 150 ms and never calls outside the instance, which keeps the "No external requests from the browser" rule.

The law mapping is one table in `places.py`:

| Where | Law key |
|---|---|
| A country of the EU or EEA | `eu` |
| GB | `uk` |
| US with region CA | `california` |
| Any other US region | `us_other` |
| CA with region QC | `quebec` |
| Any other Canadian region | `canada_other` |
| BR, AU, CH, MX, ZA, JP, CL, AR, CO, EC, PE, UY, IL, IN | the matching v1 key |
| Anywhere else | `other` |

The person can still change the law by hand, and the form says that the law follows where they live.

Free text is kept: the city field accepts whatever is typed. If nothing was picked, the country is chosen from a list (also from the gazetteer), so the law can always be worked out.

The opt-in online lookup works like this:

- It is off by default.
- It is enabled in Settings with a notice that the typed text goes to that service.
- It queries `BROKERBANE_GEOCODER_URL`, defaulting to `https://photon.komoot.io/api`, from the server.
- At most one request a second for the whole instance, only after 3 characters, and only when the local search returned fewer than 3 results.
- Nominatim's public server is never used. An operator's own Nominatim instance can be set as the URL.

**Alternatives:** browser-side Photon calls (leaks the typed text from the browser, breaks the no-external-requests rule); `cities15000` (too few small towns); the full `allCountries` file (1.5 GB).

### 2. Mailbox catalogue

`brokerbane/data/mail_providers.json` holds one entry per provider:

- the domains it serves;
- its SMTP and IMAP hosts and ports;
- `auth`, one of `app_password`, `oauth_microsoft`, `bridge`, `token` or `manual`;
- help steps with links to the provider's own pages;
- sub-address support (`+`);
- default caps (decision 4);
- the throttle signals it is known to send.

The current core `FREE_MAIL` map moves into the catalogue, so the core reads hosts from the context (it already does through `context.smtp_host`).

The catalogue covers:

- **Gmail** and googlemail;
- **Outlook.com**, hotmail, live and msn;
- **Yahoo**, plus `ymail`, `rocketmail` and the regional Yahoo domains;
- **AOL**;
- **iCloud**, me and mac;
- **GMX** (`.com`, `.net`, `.de`, `.fr`) and web.de;
- **Proton**: proton.me, protonmail.com and pm.me;
- **Tuta**: tuta.com, tutanota.com and tutanota.de, plus keemail.me, tuta.io and tutamail.com.

An unknown domain is handled in two steps:

1. Settings offers to look up the domain in Thunderbird's provider database (`https://autoconfig.thunderbird.net/v1.1/<domain>`). Only the domain is sent, and only when the person clicks.
2. The provider's own `autoconfig.<domain>` is tried next. Failing both, the person types the servers.

**Proton:**

- **Bridge:** the person gives the host and port of the Bridge they run (default `127.0.0.1:1025` for SMTP and `1143` for IMAP; in Docker, the host's address) and Bridge's own generated password. TLS uses Bridge's self-signed certificate, which Settings pins on first use (trust on first use, shown with its fingerprint).
- **Token:** `smtp.protonmail.ch:587`, for custom-domain addresses on paid plans.

**Tuta:** `manual`. The outbox, the inbox reading and the filter guidance explain what is possible: send by hand, and paste replies or forward them to a mailbox brokerbane can read.

### 3. Microsoft sign-in: device code flow with XOAUTH2

Device code suits a self-hosted server reached through any address:

1. Settings shows a short code and the address `microsoft.com/devicelogin`.
2. The person signs in on any device.
3. The server polls the token endpoint (`/consumers/oauth2/v2.0/token`).
4. No redirect address has to match the instance's hostname.

**Scopes:** `https://outlook.office.com/SMTP.Send`, `https://outlook.office.com/IMAP.AccessAsUser.All` (only if inbox tracking is on) and `offline_access`.

**Client ID:** the client ID comes from `BROKERBANE_MS_CLIENT_ID`. The image ships a default only once the maintainer has registered the brokerbane app: a public client for personal Microsoft accounts with "Allow public client flows" and device code on, and no secret. Settings explains how to register your own when neither is set.

**Tokens:**

- The refresh token is a vault secret.
- The access token is kept in memory and refreshed 5 minutes before it expires.
- A refresh that fails with `invalid_grant` marks the mailbox "sign in again" and pauses its sending.

**Core changes:** `outbound.smtp_send` and `inbound.inbox` gain an `oauth_token` path, `server.auth('XOAUTH2', …)` and `box.authenticate('XOAUTH2', …)`, chosen by the credential type in the context. `check_sign_in` now refuses only when no token is present. These are small, separate functions, listed in NOTICE.

When Microsoft answers that SMTP AUTH is disabled for the mailbox (`5.7.139` / `SmtpClientAuthentication is disabled`), the connection test says so plainly. It suggests sending by hand, or turning on authenticated SMTP in Outlook.com settings where Microsoft offers it.

**Alternatives:** the authorization code flow (needs a redirect to an address Microsoft knows, which a LAN-only instance cannot give); asking every operator to register an app (kept as an override only).

### 4. Pacing: caps, gaps, warm-up and backing off

Every letter goes to a brand-new recipient with near-identical text. That is the pattern anti-spam systems look for, so the defaults sit at a few percent of the published limits.

The defaults below are per mailbox, apply to automatic and by-hand sending alike, and can be changed by the person:

| Provider | Per day | Per week |
|---|---|---|
| Outlook.com | 10 | 50 |
| Gmail | 40 | 200 |
| iCloud | 40 | 200 |
| Yahoo, AOL | 20 | 100 |
| GMX | 20 | 100 |
| Proton (Bridge or token) | 25 | 125 |
| Proton free, Tuta (by hand) | 15 | 75 |
| Other | 20 | 100 |

The rules around those caps:

- **Ceiling:** the person may raise a cap up to 10% of the provider's published daily limit, or to twice the default where none is published, after a confirmation that names the risk.
- **Rolling windows:** days run 24 h and weeks 7 days, rolling, so a midnight boundary cannot double a burst.
- **Warm-up:** for the first 14 days after a mailbox is first used by brokerbane, caps are halved (rounded up).
- **Gaps:** automatic sends are spaced at a random 3 to 9 minutes, which replaces the core's 2-second sleep. A batch therefore trickles out through the task runner, which sends one letter per tick. The core's `smtp_send` gets a `limit=1` per call, so no long-lived SMTP session is held.
- **Throttle signals:** these stop automatic sending for that mailbox at once:
  - SMTP 421 or 4.7.x;
  - 5.4.5 (quota);
  - 5.7.x with "spam", "limit", "block" or "suspicious";
  - Outlook's `OutboundSpamException` and `5.7.520`;
  - an authentication failure right after sends that succeeded.

  When one arrives:
  - automatic sending pauses for 48 h;
  - the caps are halved for 7 days;
  - a "Needs you" item names the provider's unblock page.
- **Letters sent by hand:** each "Mark sent" is counted against the same caps. Past the cap, the outbox's buttons ask for confirmation ("Outlook may block your mailbox if you send more today") rather than refusing, because the person is the one sending. The count and the time the next letter is allowed are shown at the top of the outbox.
- **No rewording:** letters are not altered to look different. Pacing is the honest answer, and altering legal letters risks their meaning.

Storage: the table `send_log(person_id, mailbox, at, how)`, where `how` is `auto` or `manual`, and `mailbox_state(person_id, first_used_at, paused_until, reduced_until)`.

### 5. The vault: envelope encryption under the sign-in password

**Key setup:**

- The sign-in password goes through scrypt (N=2^17, r=8, p=1, a 16-byte salt) to give a key-encrypting key (KEK).
- A random 32-byte data key encrypts each secret with AES-256-GCM. Each value gets its own nonce, and the secret's name is the associated data, so values cannot be swapped between slots.
- `secrets.json` holds `{version, kdf params, salt, wrapped data key, entries}`.
- The password hash used to sign in stays separate from the KEK and is derived with a different salt and label, so knowing the login hash does not give the KEK.

**Unlocking:**

- Signing in unlocks the vault: the data key is unwrapped and held in process memory only.
- **Lock now**, signing out, and an idle timeout lock it by dropping the key. The idle timeout defaults to "stay unlocked until restart", because unattended schedules need it; 1 h, 8 h and 24 h can be chosen.
- After a restart the vault is locked until someone signs in.
- Tasks that need a secret while it is locked are held as "waiting for unlock" and run on unlock. Tasks that need no secret (writing letters, reports) run as usual.

**Password changes:** changing the sign-in password re-wraps the data key, and no secret is re-encrypted. A forgotten password means resetting the instance's password and entering the secrets again; Settings says this before the person sets the password.

**Secrets from the environment:** `FDB_SMTP_PASS` and `BROKERBANE_LLM_API_KEY` bypass the vault by nature, and Settings marks them "kept outside the vault". `BROKERBANE_PASSWORD` (the sign-in password from the environment) means the KEK can be derived by anyone who can read the environment; Settings warns that this weakens the vault to plain-file strength.

**Credential choice:** Settings ranks the options for each provider:

1. Hands-off: nothing stored.
2. A scoped OAuth token (Outlook `SMTP.Send`), revocable from the account page.
3. An app password, revocable and separate from the account password.

It recommends a mailbox used only for brokerbane where the person's letters allow it. The README gets a "Protecting your mailbox" section with the threat table below.

**Hands-off mode** (per person): no mailbox credential is stored. Sending is by hand with pacing, and replies come by paste or through a forwarding address the person sets up to a mailbox brokerbane reads with its own credential. Inbox tracking then holds only that mailbox's secret.

| Attacker gets | v1 | Vault locked | Vault unlocked | Hands-off |
|---|---|---|---|---|
| A copy of the data folder or a backup | the passwords | nothing usable | nothing usable | nothing |
| Read access to files on the running host | the passwords | nothing usable | nothing usable (key only in memory) | nothing |
| Control of the running process | the passwords | the password at the next sign-in | the passwords | nothing |
| The model provider | nothing | nothing | nothing | nothing |

**Migration:** at the first sign-in after upgrading, a v1 plain `secrets.json` is encrypted and the plain file is overwritten and removed. A copy named `secrets.v1.json` is never left behind. The password hash moves into the new structure.

Python cannot reliably wipe memory. The key lives in one `bytearray` that is overwritten on lock, which is best effort, and the README says so.

**Alternatives:**

- A key in an environment variable (the same place as the data in most setups);
- the OS keyring (not available in a container or on StartOS);
- an external KMS (breaks "no external services");
- per-request unlock by typing the password (breaks schedules).

### 6. Inbox tracking

A schedule (default every 6 hours) reads only the folders the person picks. The default is a folder named `brokerbane`; INBOX can be added. Reading is read-only (`EXAMINE`), messages stay unread, and only mail since the first letter is searched. The core's existing rules about who may change a request still apply.

Settings shows a filter rule to create in the mail app, written for that provider's filter screen: when the subject contains `[req-` (every letter's subject carries its `[req-xxxxxxxx]` reference), or the sender is a broker domain brokerbane wrote to, move the message to `brokerbane`. The filter is a one-time copy and paste, and brokerbane's view of the mailbox shrinks to that folder.

Where the provider supports sub-addressing (Gmail, Outlook.com, iCloud, Proton, Fastmail), letters carry `Reply-To: name+brokerbane@domain`, so a filter on the recipient is exact.

Forwarding option: the person forwards broker replies from their personal mailbox to a dedicated mailbox, and brokerbane reads that. The core matches replies by the request reference and the broker's domain, and `person.own_emails` already allows several addresses.

**Alternatives:** reading the whole INBOX (works, and is still offered, but sees everything); a hosted inbound address (needs an outside service).

### 7. Model connections

- **OpenRouter sign-in:**
  1. Clicking it creates a PKCE verifier and challenge (S256), stores the verifier server-side for 10 minutes and redirects to `https://openrouter.ai/auth?callback_url=<instance>/api/llm/openrouter/callback&code_challenge=…`.
  2. The callback exchanges the code at `/api/v1/auth/keys` for a key, which goes into the vault.
  3. If OpenRouter refuses the instance's callback address (plain-HTTP LAN addresses may be refused), Settings falls back to pasting a key and says why.
- **Gemini preset:** the OpenAI-compatible endpoint `https://generativelanguage.googleapis.com/v1beta/openai/` with an API key.
- **Model discovery:** `GET {base}/models` (OpenAI kind) or `GET /v1/models` (Anthropic) fills a model picker, and typing a name stays possible.
- **Local server discovery:**
  - **Where it looks:** `localhost`, and `host.docker.internal` inside a container.
  - **Ports:** Ollama 11434, LM Studio 1234, vLLM 8000, llama.cpp 8081, Jan 1337.
  - **When:** it runs only when the person opens the model list.
  - **Request:** one short `GET /v1/models` to each with a 500 ms timeout.
- **Disclosure wording:** worded by where the address is.
  - Local: "This model runs on your network: your details stay there."
  - Hosted: "<host> receives your name, email addresses, city and the text of broker replies the agent reads."
  - The words come from the address, never from the preset name.
- **Subscriptions:** the Anthropic preset notes that a Claude subscription cannot be used here, only an API key. The OpenAI preset says the same for ChatGPT.

### 8. One broker list for the instance

**Storage:**

- The registry list moves to `data/brokers/list.json`, written by a refresh.
- `roster.take` runs against it, and every person's engine state gets the instance list merged in when the gateway loads it.
- The merge copies entries the person does not have and updates the ones they do. Entries a person added by hand (`source: 'added by you'`), skips and requests stay per person.

**Refreshing:**

- A refresh by anyone (or the weekly routine) refreshes the instance copy once and applies it to everyone.
- A new person gets the instance list when created, so Sam starts with every broker Not started.

**Sources:**

- **Vermont:** added to `registry.SOURCES` with `url: ''`. The operator downloads the CSV from the Secretary of State's bulk download and imports it, like Oregon and Texas. The reader is written against the published column headings and refuses the file if they change.
- **Imported lists:** the operator imports a CSV (name, email, website, rights page) or JSON file under a source name of their choosing. The rows are marked with that source, shown as "imported by you" with the source name, and never mixed into the official counts.
- **Lists from others:** reviewed additions from the community go through a pull request to `more_brokers.json`, as now.

**Brokers screen:** a "Sources" panel shows each source with its count, when it was last refreshed or imported, and a link to its official page.

## Risks / Trade-offs

- **Microsoft may refuse SMTP for some personal mailboxes** even with OAuth. The test detects it and points to sending by hand. Nothing more can be done.
- **The brokerbane Entra app needs maintaining.** It is free, but it shows the maintainer as publisher, and unverified-publisher warnings may show on consent. Operators can use their own.
- **Low caps make a first full round slow:** about 50 days for 500 brokers on Outlook. The overview shows the expected finish date, so the trade-off is visible, and the person can raise caps within the ceiling.
- **The vault depends on the sign-in password.** A weak password means a weak vault. Sign-in already requires 12 or more characters, and Settings checks for an obviously weak one.
- **"Unlocked until restart" protects at rest, not at runtime.** This is said plainly in Settings and the README.
- **GeoNames grows the image by about 14 MB** (172,000 places with alternate names, built from an 11 MB download). That is acceptable; `cities15000` would cut it to a few MB at the cost of towns under 15,000 people.
- **The Photon public service may change its terms.** It is off by default and can be pointed elsewhere.
- **Reported limits for Yahoo, GMX and Outlook free accounts are not official.** The caps are kept well below them, and the person can lower them.

## Migration Plan

1. A database migration adds `send_log`, `mailbox_state` and `places_settings`.
2. On upgrade, the first sign-in turns the plain secrets file into the vault, and the gateway merges each person's broker list into `data/brokers/list.json` (taking the union) before using it.
3. Rollback to v1: v1 cannot read the vault, so the release notes ask the person to export the secrets with `brokerbane vault export --plain` before going back.

## Open Questions

- **Does the maintainer register the brokerbane Entra app**, so that Outlook works without any setup by operators? This is assumed yes. The client ID is published in the image and the README.
- **Should the Gmail API (`gmail.send`) be the next change?** It narrows Gmail access to sending, but needs a Google Cloud client per operator.
