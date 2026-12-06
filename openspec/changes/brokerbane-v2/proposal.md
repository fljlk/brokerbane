## Why

Using v1 for real shows six gaps:

- **Setup is fiddly.** Where you live is typed into four loose fields, so it is easy to get wrong, and the law a letter quotes depends on it.
- **Big mailboxes are left out.** Outlook.com, Hotmail and Live accept only Microsoft's own sign-in. Proton needs its Bridge. Tuta has no IMAP or SMTP at all.
- **Mailboxes get blocked.** A run of near-identical letters to new recipients looks like spam, and Outlook blocks the account. This happens even when the letters are sent by hand.
- **The mailbox password is kept in plain text.** It sits in a file on the server, and the person rightly wants it protected even if the server is compromised.
- **Replies are not tracked.** They land in a personal inbox that brokerbane never reads, so requests never move past "sent".
- **New people get no broker list.** Each person holds their own copy, so a newly added person such as Sam shows 0 Not started until someone refreshes it for them.

## What Changes

- **Where you live:** one search box with type-ahead suggestions drawn from a gazetteer that ships with brokerbane (GeoNames, CC BY 4.0).
  - Typing a place never leaves the server.
  - Picking a suggestion fills in the city, the region, the country and the law. Anything else can still be typed.
  - Online lookup for small places is an opt-in. It uses Photon or the operator's own geocoder, never Nominatim's public server, whose policy forbids autocomplete.
- **Mailbox providers:** a catalogue covering Gmail, Outlook.com, Yahoo, iCloud, AOL, GMX, Proton and Tuta. Each entry gives the sign-in method, the servers, step-by-step help and sending limits.
  - Any other provider is set up from Thunderbird's public provider database (only the domain is sent) or by hand.
  - Outlook.com gets Microsoft sign-in (OAuth2 device code, with XOAUTH2 for SMTP and IMAP).
  - Proton works through Proton Mail Bridge, or an SMTP token on paid plans with a custom domain.
  - Tuta is send-by-hand only, and the person is told why.
- **Sending limits:** daily and weekly caps per mailbox, set far below each provider's published limits.
  - A gap between automatic sends.
  - A warm-up period for a newly connected mailbox.
  - Automatic sending stops at the first sign the provider is throttling.
  - Letters sent by hand count towards the same caps. The outbox shows the count and warns before the person goes past it.
  - Letters are not reworded to slip past spam filters. Sending is paced instead.
- **Secret vault (BREAKING for the secrets file):**
  - Mailbox credentials and model keys are encrypted at rest under a key derived from the sign-in password.
  - The key is held only in memory while the vault is unlocked.
  - The vault locks on demand, on sign-out, or after a period without use.
  - Work that needs a secret while the vault is locked waits for it to be unlocked.
  - Prefer a scoped, revocable token (Outlook's `SMTP.Send`) over a password that opens the whole mailbox.
  - A **hands-off mode** keeps no mailbox credential on the server at all. It is the only mode in which a compromised server cannot reach the mailbox, and Settings says so.
  - v1's plain-text secrets file is migrated into the vault at the first sign-in, and the plain copy is removed.
- **Inbox tracking:** a scheduled, read-only check of the folders the person chooses.
  - brokerbane suggests a mail filter (on the request reference in the subject) that moves broker replies into a folder of their own, so brokerbane never needs to read the rest of the mailbox.
  - A Reply-To sub-address is added where the provider supports one.
  - Brokers' replies can also be forwarded to a dedicated mailbox.
- **Model connections:**
  - OpenRouter sign-in (OAuth PKCE), which yields a key the person controls and can revoke.
  - A Google Gemini preset.
  - Model names are listed by the endpoint itself.
  - brokerbane looks for local servers it already knows (Ollama, LM Studio, vLLM, llama.cpp, Jan).
  - The data notice states plainly what a hosted model receives and what a local one keeps on the person's network.
  - Consumer subscriptions (Claude, ChatGPT) cannot be used. Anthropic's terms forbid their use in third-party apps. Settings explains this.
- **Broker list:**
  - One instance-wide copy, so every person, Sam included, starts with every broker Not started.
  - Vermont's registry is added as a fourth official source, imported by hand like Oregon and Texas.
  - The operator can import a CSV or JSON list under a named source.
  - The Brokers screen shows where each broker came from, the count per source and when it was last refreshed.

## Capabilities

### New Capabilities

- `location-lookup`: type-ahead place search from a bundled gazetteer, mapping a chosen place to city, region, country and law, with an opt-in online lookup.
- `mailbox-connections`: the provider catalogue, sign-in methods (app password, Microsoft OAuth, Proton Bridge or token, by hand only), discovery for unknown providers, and the connection test.
- `send-pacing`: per-mailbox daily and weekly caps, gaps, warm-up and throttle detection, for automatic and by-hand sending alike.
- `inbox-tracking`: a scheduled read-only check limited to chosen folders, filter-rule guidance, a Reply-To sub-address and the forwarding option.

### Modified Capabilities

- `secret-storage`:
  - secrets are encrypted under a key derived from the sign-in password;
  - adds vault locking, OAuth tokens as secrets and the hands-off mode;
  - migrates v1's plain-text file.
- `llm-connections`: adds OpenRouter sign-in, the Gemini preset, model discovery, local server discovery and the new disclosure wording.
- `broker-registry`: adds the shared instance-wide list, the Vermont source, imported lists and per-source counts.
- `household-profiles`: a new person starts with the full broker list.
- `deletion-requests`: sending through the mailbox uses whatever credential the provider takes, within the sending limits.
- `engine-bridge`: the core receives a mailbox credential (password or OAuth token) from the unlocked vault.
- `reply-handling`: inbox reading is limited to the chosen folders.
- `dashboard-ui`: Settings and Outbox gain the place search, the provider picker, the vault controls and the sending count.

## Impact

- **Code:**
  - new modules `brokerbane/places.py`, `mailboxes.py`, `pacing.py`, `oauth.py` and `vault.py` (rewritten);
  - core changes to `outbound.py` and `inbound.py` (XOAUTH2, folders, Reply-To, throttle signals), noted in NOTICE;
  - `engine.py` and `people.py` share the broker list;
  - `api.py`, `tasks.py`, `web/assets/js/screens/settings.js` and `outbox.js`.
- **Data:**
  - `brokerbane/data/places.sqlite` (built from GeoNames cities1000, about 140k places, a few MB) and `mail_providers.json`;
  - a database migration for send counts and vault metadata;
  - the secrets file format changes, with automatic migration.
- **Dependencies:** adds `cryptography` (AES-256-GCM). This is the only new runtime dependency, with wheels for x86-64 and arm64.
- **Outside services:**
  - **Microsoft sign-in** needs an Entra app registration for brokerbane (a public client for personal accounts with device code enabled). The maintainer registers it once, and an operator can set their own with `BROKERBANE_MS_CLIENT_ID`.
  - **OpenRouter sign-in** needs no registration.
  - **Thunderbird provider database** and **Photon:** contacted only when the person asks.
- **Credits:** GeoNames (CC BY 4.0) in NOTICE and the README.

## Out of scope

- **Gmail OAuth.** SMTP and IMAP access through OAuth needs Google's restricted full-mail scope, which opens no less than an app password. It also needs a Google Cloud client per operator, whose tokens expire after 7 days unless the app is verified. Gmail stays on app passwords. Sending through the Gmail API with the narrower `gmail.send` scope can come later.
- **Signing in with a Claude or ChatGPT subscription.**
- **Tuta automation.** Tuta offers no IMAP, SMTP or bridge.
- **Running Proton Bridge for the person.** brokerbane connects to a Bridge the person runs.
- **Rewording letters to dodge spam filters,** and spreading sending over several accounts.
- **Paid geocoding services.**
- **Protecting secrets from an attacker who controls the running server while the vault is unlocked.** No design can do this when the server itself sends the mail. Hands-off mode is the answer for those who need that guarantee.
