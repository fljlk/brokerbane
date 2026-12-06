# brokerbane

**Self-hosted data broker removal, with an agent that does the asking.**

brokerbane writes legal deletion and opt-out letters to hundreds of registered data brokers in your name, sends
them from your own mailbox when you say so, reads what brokers write back, chases the ones that go quiet, and asks
again on a cycle because brokers buy the same data back. You follow all of it on a dashboard, hand the routine work
to an agent driven by the language model you choose, and let scheduled tasks keep it going. It runs on your own
server, and your details stay there.

brokerbane is built on [f\*ck_data_brokers](https://github.com/gary23w/f-ck_data_brokers), the free tool that writes the
letters, knows the laws and reads the replies. It is an independent open-source project, not affiliated with,
endorsed by or connected to any commercial data-removal service.

> **By using brokerbane you accept the [policy](POLICY.md)** (from f\*ck_data_brokers): you send the letters, in your
> own name, and you are responsible for them. It is not legal advice.

## What it does

| | |
|---|---|
| **Removal letters** | Brokers from the official California, Oregon, Texas and Vermont registries, reviewed reports, and platforms you name. Each letter quotes the law where you live and gives the broker your name, email and city, never a street address, a birthday or an ID. |
| **Replies** | Paste a reply, or let it read your inbox (read-only). It tells you what the broker means, writes your answer to an ID demand or a refusal, never clicks their links, and only believes a "write to us here" address on the broker's own domain. |
| **Chasing** | A reminder after the legal deadline, a final notice after a second refusal, then the regulator for your law and what to send them. |
| **Monitoring** | A broker that says it deleted you is asked again after 90 days (30 to 365, or off). Every broker sits in one status: Not started, In progress, Needs you, Monitoring or Completed. |
| **Broker overview** | Category and severity with the reason shown, plus each broker's compliance and response time, computed from your own requests. Nothing is guessed: no source means "unknown". |
| **Custom removals** | Paste a page on any site that shows you. brokerbane reads that site's own pages for a privacy contact, shows you what it found, and files the request once you confirm. |
| **Household** | Up to 10 people per instance, each with their own details, mailbox, requests and history. Letters always go out in that person's own name. |
| **Monthly reports** | What was done and what still needs you, in the dashboard and, if you like, by email to yourself. |
| **Agent** | Chat with an agent that uses the same tools, shows each step, and asks you before anything leaves the server. |
| **Tasks** | The routine, letters, sending, inbox, chasing, reports or a written instruction for the agent, run now or on a schedule. |

**What it never does:** send your ID, street address or birthday; click a broker's link; get past a CAPTCHA for
you; write to a broker twice for the same request; or call something deleted because a letter went out. A broker
saying "deleted" is shown as "they say deleted".

## Quick start with Docker

```sh
docker compose up -d
```

Open <http://localhost:8080> and choose a password. Then:

1. **Settings**: who the letters are from (full legal name, email, and where you live: start typing your town and pick it).
2. **Settings, Mailbox**: connect your mailbox, or choose hands-off and send each letter yourself.
3. **Brokers**: refresh the list from the registries. It is shared by everyone in the instance.
4. **Outbox**: write the first letters. They go out a few a day, paced so your mail provider does not block you.
5. **Overview**: accept the weekly routine, and come back when brokers answer.

Without compose:

```sh
docker build -t brokerbane .
docker run -d -p 8080:8080 -v brokerbane-data:/data brokerbane
```

## From source

Python 3.11 or newer, on Linux, macOS or Windows:

```sh
python -m venv .venv
. .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
brokerbane serve
```

The dashboard opens on <http://localhost:8080>, with your data in `~/.brokerbane`.

## Where you live

The profile form suggests places as you type, from a list of about 140,000 towns, regions and countries that ships with
brokerbane ([GeoNames](https://www.geonames.org/), CC BY 4.0). The search runs on your server and needs no internet.
Picking a place fills in the city, region, country and the law your letters quote; you can still change the law, and
you can keep a town that is not on the list (then choose the country).

An online lookup for small places is off by default. When you switch it on, the server sends what you type to
`BROKERBANE_GEOCODER_URL` (default [Photon](https://photon.komoot.io)) after three characters, at most once a second,
only when the bundled list has fewer than three matches. OpenStreetMap's public Nominatim server is never used: its
policy forbids search-as-you-type. Rebuild the list with `python -I scripts/build_places.py --download-to <empty folder>`.

## Your mailbox

| Provider | How brokerbane signs in | Default pace (day / week) |
|---|---|---|
| Gmail | app password (turn on 2-Step Verification first) | 40 / 200 |
| Outlook.com, Hotmail, Live | Microsoft sign-in, limited to sending (Microsoft no longer accepts passwords or app passwords) | 10 / 50 |
| Yahoo, AOL | app password | 20 / 100 |
| iCloud | app-specific password | 40 / 200 |
| GMX, web.de | password or app password (switch on IMAP/SMTP access in their settings) | 20 / 100 |
| Proton | [Proton Mail Bridge](https://proton.me/mail/bridge) running on your computer, or an SMTP token (paid plans with your own domain); free plans: by hand | 25 / 125 |
| Tuta | by hand only: Tuta offers no IMAP, SMTP or bridge | 15 / 75 |
| Anything else | servers found from Thunderbird's public provider list (only the domain is sent, when you ask) or typed in | 20 / 100 |

**Why so slow.** Every letter goes to a new recipient with nearly the same text, which is exactly what spam filters
look for; Outlook in particular blocks accounts for it long before any published limit. So brokerbane:

- keeps to a daily and a weekly cap per mailbox, far below each provider's published limit (you can lower them, or raise
  them up to a ceiling after a warning);
- halves the caps for the first 14 days after it first sends from a mailbox;
- leaves 3 to 9 minutes between letters;
- stops sending for 48 hours, and halves the caps for a week, at the first sign that the provider is throttling, and
  tells you where to unblock the account;
- counts the letters you send by hand too, and warns you before you go past the cap;
- never rewords letters to slip past filters.

The outbox shows today's count and when the last waiting letter will have gone. A first round of 500 brokers takes
about ten weeks on Outlook and about three on Gmail.

**Microsoft sign-in** uses Microsoft's device code: Settings shows a code, you approve it on any device at
microsoft.com/devicelogin, and brokerbane gets a token that can send mail (and read it, if you turn inbox tracking on)
but cannot sign in to your account. Some newer Outlook.com mailboxes have authenticated SMTP switched off by Microsoft;
the connection test says so, and sending by hand still works.

The sign-in needs a Microsoft app registration, whose client ID goes in `BROKERBANE_MS_CLIENT_ID`. A personal
Microsoft account cannot register one until it has an Azure directory of its own (a free Azure account creates it).
[docs/microsoft-sign-in.md](docs/microsoft-sign-in.md) walks through every step, from the directory to the first
connection, with the error messages you may meet on the way.

## Tracking replies

brokerbane can read brokers' replies itself, read-only, every six hours, so requests move on without you pasting
anything. It reads only the folders you choose: by default a folder named `brokerbane`. Settings gives you a filter for
your mail provider that moves broker replies there (every letter's subject carries its `[req-…]` reference, and the
filter also matches the brokers' domains), so brokerbane never needs to see the rest of your mail. Where your provider
supports it (Gmail, Outlook.com, iCloud, Proton), letters can carry a `you+brokerbane@…` reply address to make the
filter exact.

Prefer not to connect your personal mailbox at all? Have a filter forward broker replies to a separate mailbox and let
brokerbane read that one. Replies forwarded automatically keep the broker as sender and count; replies you forward by
hand are shown to you to confirm.

## Protecting your mailbox

Mailbox passwords, sign-in tokens and the model key are kept in `secrets.json`, encrypted (AES-256-GCM) under a key
derived from your sign-in password (scrypt). That key exists only in the server's memory, from the moment you sign in
until the vault locks: when you press **Lock now**, when you sign out, after the idle time you chose, and on every
restart. Work that needs a secret while the vault is locked (sending, reading the inbox) waits and runs when you unlock;
everything else carries on.

| Someone gets | Vault locked | Vault unlocked | Hands-off |
|---|---|---|---|
| a copy of the data folder or a backup | nothing usable | nothing usable | nothing |
| read access to files on the running server | nothing usable | nothing usable | nothing |
| control of the running server | your password at your next sign-in | your mailbox credential | nothing |
| the model provider | nothing | nothing | nothing |

No design can keep a credential from a server that is itself sending the mail. If that matters to you, choose
**hands-off** for that person: brokerbane stores no mailbox credential at all, writes the letters, paces them, and you
send them from your own mail app. Otherwise, in order of preference:

1. a scoped, revocable token (Outlook's send-only Microsoft sign-in);
2. an app password, which you can revoke on its own;
3. a mailbox used only for brokerbane.

Use a long sign-in password: the vault is only as strong as it. Forgetting it means resetting it (`brokerbane vault
reset`) and entering the secrets again. Values set in the environment (`FDB_SMTP_PASS`, `BROKERBANE_LLM_API_KEY`) are
kept outside the vault, and a sign-in password set with `BROKERBANE_PASSWORD` lets anyone who can read the environment
open it; Settings warns about both. Python cannot reliably wipe memory, so locking clears the key on a best-effort basis.

## Connecting a language model

The agent needs a model that can call tools. Choose one in **Settings, Language model**, or set it in the environment.
**List models** asks the endpoint which models it has, and **Find local servers** looks for Ollama, LM Studio, vLLM,
llama.cpp and Jan on this computer. Use the test button before you save.

| Kind | Works with | Address |
|---|---|---|
| OpenAI-compatible | Ollama, LM Studio, vLLM, llama.cpp server, Jan, OpenAI, Google Gemini, OpenRouter, Groq, Mistral, Together | for example `http://localhost:11434/v1` |
| Anthropic | the Anthropic Messages API | `https://api.anthropic.com` |

**OpenRouter** can be connected by signing in: you approve on OpenRouter's site and brokerbane receives a key you can
revoke there. OpenRouter may refuse a plain-HTTP address on your network as the return address; paste a key instead
then. Other providers take an API key. A ChatGPT subscription, or a consumer subscription to Anthropic's apps, cannot
be used here; Anthropic's terms forbid using that sign-in in other apps.

**What the model sees:** your name, email addresses, city, where you live, the brokers' names and the text of replies the
agent reads. Never your passwords. Settings words this from the address you enter: a model on your own network keeps
all of that there; a hosted one receives it. Small local models call tools less reliably; models from about 14 billion
parameters upward do much better.

No model? Everything except the chat works without one: the dashboard, the tasks and the reports.

To try the agent without any model, `python scripts/fake_llm.py` starts a scripted stand-in on
`http://127.0.0.1:11500/v1` that answers a few plain requests with the matching tool.

## A classifier for broker replies

Replies are read by rules and by the phrases you teach. You can also link a classification model, on your own network
or rented, to read the replies the rules cannot. It is off until you switch it on in **Settings, Model, Reply
classifier**, and the rules always remain: if the model is off, unreachable, slow or unsure, the rules' answer stands.
The model only ever names the kind of reply (done, refused, wants ID and so on); addresses, links and answers stay
with brokerbane's own checks.

| Kind | Works with | Address |
|---|---|---|
| Jev-compatible (`POST /v1/systemone`) | Laya and Kev on your computer, Jev (TypeSafe) hosted | `http://localhost:8000` (Laya), `http://localhost:8009` (Kev) |
| Classification endpoint | any HTTP service taking `{"text", "labels"}` and returning `{"label", "score"}` (or a list of them) | the full URL |
| OpenAI-compatible or Anthropic | a chat model, asked for one label | as for the agent |
| The agent's model | the connection above, reused | |

**When the model is asked.** "Fill gaps" (the default) gives the model only the replies the rules call unclear.
"Model first" lets it read every reply, with the rules deciding when it is unsure. In a trial on invented replies, an
untrained Laya read fewer replies right than the rules alone, but filled their gaps well, hence the default. The
**test** button reads about twenty shipped, invented replies and shows how many the model, the rules and your chosen
mode get right: use those scores to pick the mode and the threshold (0.5 by default). For Jev-compatible servers the
threshold is compared with Jev's own confidence (`x_jev_confidence` when the server gives it).

**Running Laya on your computer** (about 0.8 GB of weights; a GPU helps but is not needed):

```
pip install "laya[serve]"
LAYA_HOST=127.0.0.1 LAYA_DEVICE=cuda LAYA_MODELS=english LAYA_DEFAULT_MODEL=english laya-serve
```

Leave out `LAYA_DEVICE=cuda` to run on the CPU. For CUDA, install a CUDA build of PyTorch first. Kev runs with its own
server (`python -m kev.serve --run <model> --port 8009`); see its README for the sizes and the memory each needs.

**What leaves your machine.** For a model on your own network, nothing. For a public address, the classifier stays
off until you tick the box naming that host, and the box clears if the host changes. It then receives the text of each
reply it reads, with your name, email addresses and city replaced as they are written in your profile, and never a
password or key.

## Approvals and autonomy

| Action | Ask me first (default) | Autonomous |
|---|---|---|
| Sending letters (`fdb_send`) | waits for your approval | runs |
| Recording on your behalf (marking sent, an ID wall, saving a task, confirming a custom contact) | waits | runs |
| Changing who the letters are from (`fdb_setup`) | waits | **still waits** |
| Everything else (reading, writing drafts, reading replies) | runs | runs |

Approvals appear in the chat and on the Agent screen. Each one runs exactly once, with the arguments shown, and they
survive a restart. Scheduled tasks follow the same rules: a weekly send in "ask" mode writes the letters and waits for you.

## Configuration

Environment variables take precedence over Settings. A value set here shows as "set by the environment" in the dashboard.

| Variable | Default | What it does |
|---|---|---|
| `BROKERBANE_DATA` | `~/.brokerbane` (`/data` in the image) | where everything is kept |
| `BROKERBANE_HOST`, `BROKERBANE_PORT` | `127.0.0.1`, `8080` (`0.0.0.0` in the image) | where the dashboard listens |
| `BROKERBANE_PASSWORD` | none: chosen on first visit | the sign-in password; it cannot then be changed from the dashboard |
| `BROKERBANE_TZ` | `UTC` | the time zone schedules run in |
| `BROKERBANE_LLM_KIND` | | `openai` or `anthropic` |
| `BROKERBANE_LLM_BASE_URL`, `BROKERBANE_LLM_MODEL`, `BROKERBANE_LLM_API_KEY` | | the model connection |
| `BROKERBANE_LLM_TIMEOUT` | `120` | seconds to wait for the model |
| `BROKERBANE_AGENT_STEPS` | `24` | the most steps one agent run may take |
| `BROKERBANE_CLASSIFIER_ENABLED` | off | `1` switches the reply classifier on |
| `BROKERBANE_CLASSIFIER_KIND` | `systemone` | `systemone`, `endpoint`, `openai`, `anthropic` or `agent` |
| `BROKERBANE_CLASSIFIER_BASE_URL`, `BROKERBANE_CLASSIFIER_MODEL`, `BROKERBANE_CLASSIFIER_API_KEY` | | the classifier's address, model and key |
| `BROKERBANE_CLASSIFIER_MODE` | `fill_gaps` | `fill_gaps` or `model_first` |
| `BROKERBANE_CLASSIFIER_THRESHOLD`, `BROKERBANE_CLASSIFIER_TIMEOUT` | `0.5`, `20` | the confidence below which the rules decide; seconds to wait |
| `BROKERBANE_CLASSIFIER_REMOTE_OK` | | `1` agrees to send reply text to a public classifier address |
| `FDB_SMTP_PASS` | | mailbox app password for the first person |
| `FDB_SMTP_HOST`, `FDB_SMTP_PORT`, `FDB_SMTP_USER`, `FDB_SMTP_SSL`, `FDB_IMAP_HOST` | known for the providers above | mail servers for other providers (first person) |
| `BROKERBANE_TRUSTED_PROXIES` | `127.0.0.1` | proxies whose forwarded headers are trusted |
| `BROKERBANE_MS_CLIENT_ID` | the one shipped, if any | the Microsoft app used for Outlook.com sign-in |
| `BROKERBANE_GEOCODER_URL` | `https://photon.komoot.io/api` | the online place lookup, used only when switched on |
| `BROKERBANE_IN_CONTAINER` | detected | set to `1` so local model discovery also looks on the container's host |

## Where your data lives

Everything is in the data folder: one folder per person (`people/<id>/engine/state.json` and the outbox, in the same
format as f\*ck_data_brokers), `brokerbane.db` (conversations, tasks, approvals, the history of each request) and
`brokers/list.json` (the broker list everyone shares) and `secrets.json` (the sign-in password hash and, encrypted,
mailbox credentials and the model key; readable only by the service). Nothing is
uploaded anywhere except the letters you send and the prompts to the model you chose. Back up the folder; delete it
and everything is gone.

Already using f\*ck_data_brokers? Copy your `~/.fuck_data_brokers` folder into `people/<id>/engine` (find the id with
`brokerbane people`) before starting brokerbane.

## Where the broker list comes from

One list serves everyone in the instance, so a person you add starts with every broker Not started; each person's
skips, requests and hand-added brokers stay their own. The Brokers screen shows every source with its count and date:

- **California**: read live from the [CPPA registry](https://cppa.ca.gov/data_broker_registry/) on every refresh.
- **Oregon, Texas, Vermont**: their websites do not let programs fetch the list, so download the file from the official
  page (linked on the Brokers screen) and import it there.
- **Reviewed additions and platforms**: shipped with brokerbane (`brokerbane/core/data/`); add one with a pull request.
- **Your own lists**: import a CSV or JSON file (name, email, website, rights page) under a name you choose. Rows without
  a name, or without both an email and a rights page, are skipped and counted.

### Only the brokers that can hold you

Every broker carries the regions whose people it holds, and by default a person is written to, chased and asked again
only by brokers that can hold them, judged from where they live:

- A company from a US state registry holds **US residents**, plus the place of its own country domain (a website or
  privacy address at `.de` adds the EU, `.co.uk` the UK; `.io`, `.ai`, `.co` and the like add nothing).
- A reviewed addition holds the places in its `only`; platforms, imported lists and brokers you add hold everyone.
- A reviewed correction in `more_brokers.json` (`regions`, with evidence read on the company's own pages, such as a
  privacy notice naming a GDPR Article 27 representative) overrides all of that.

For a person in France this means the reviewed EU brokers, and registry companies with an EU domain. US-only registry
companies are listed under "Outside where you live" on the Brokers screen: they get no letter and no reminder, and
first letters to them that were never sent are set aside. Their replies are still read. Include any broker there, or
switch on "Write to brokers in every region". From the command line: `brokerbane cli regions`, `regions include NAME`,
`regions back NAME`, `regions every`, `regions mine`.

A broker that answers "we only hold data on US residents" or "the CCPA applies to California residents only" closes the
request as **not applicable** (counted as Completed, never asked again) and is set aside for that person. For someone
living in the US, the same answer is read as a refusal and answered.

## Severity, categories and compliance

- **Category** comes only from [`brokerbane/data/broker_meta.json`](brokerbane/data/broker_meta.json), where every entry links to its evidence on the company's own site. Add one with a pull request.
- **Severity**: high for a people-search site, or when California's registry says the broker collects sensitive data (minors, precise geolocation, biometrics, reproductive health and the like); medium for marketing, risk and identity, financial, recruitment or health brokers, or when the registry says it sold data to a foreign actor, governments, law enforcement or an AI developer; low for a platform; unknown otherwise.
- **Compliance**: compliant when every answer came within the legal deadline; inconsistent when one came late or only after a reminder; resistant after a refusal, an ID wall or silence after a reminder; not rated yet until a deadline has passed. Response time is the median from sending to the final answer. Both count only this instance's requests.

## Command line

```sh
brokerbane serve                      # the dashboard, the agent and the task runner
brokerbane people                     # who is in this instance, with their ids
brokerbane cli --person <id> status   # the removal core's own commands, for one person
brokerbane mcp --person <id>          # the core's MCP server, for an outside AI client
brokerbane vault export --plain       # write the secrets out unencrypted (to go back to an older version)
brokerbane vault reset                # forgot the sign-in password: start again, secrets are discarded
```

Inside the container: `docker exec <container> brokerbane cli status`.

## Development

```sh
pip install -e ".[dev]"
python -m pytest
python -m ruff check brokerbane tests scripts
python scripts/upstream_changes.py    # what f*ck_data_brokers changed since the fork
```

The project is planned with [OpenSpec](https://github.com/Fission-AI/OpenSpec): the specifications live in `openspec/`.
The dashboard is plain HTML, CSS and JavaScript modules with no build step, designed with the
[Hallmark](https://github.com/nutlope/hallmark) design skill (Console theme).

## Credit

The removal core in `brokerbane/core/` is a fork of [gary23w/f-ck_data_brokers](https://github.com/gary23w/f-ck_data_brokers)
(MIT). The letters, the laws they quote, the reply rules and the broker lists are its work; see [NOTICE](NOTICE) for the
forked commit and what brokerbane changed. Place names: [GeoNames](https://www.geonames.org/) (CC BY 4.0). Fonts: Host Grotesk and Atkinson Hyperlegible Mono
(SIL Open Font License).

## Licence

MIT. See [LICENSE](LICENSE). The broker list is a public record published by the State of California (with the Oregon
and Texas registries) and is not covered by this licence.
