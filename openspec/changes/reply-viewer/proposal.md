# Read a broker's reply in the dashboard

## Why

Brokers often answer with something to do: a link to confirm the request, a form, a portal. brokerbane read those
replies and said what they meant, but the person had to find the mail in their mailbox to act on it.

## What Changes

- The inbox check keeps each mail it matches to a request, as it arrived, in the person's data folder (`replies/`,
  named by content), and lists it on the request.
- A request's page shows its replies. Opening one shows the mail in a sandboxed frame (no script, nothing fetched from
  the internet, links in a new tab) with its links listed beside it.
- A route returns a kept mail made safe to show, only for the request it belongs to.
- A reply sent through a privacy-request service (OneTrust and others) is matched to the broker its sender name or
  subject names, when exactly one open request fits; it is acted on only when it names the request.

## Capabilities

### Modified Capabilities

- `inbox-tracking`: replies are kept with their request and can be read safely.

## Impact

- `brokerbane/core/inbound.py` (keep the mail), `brokerbane/mailview.py` (new: the safe page), `brokerbane/engine.py`,
  `brokerbane/api.py`, `web/assets/js/screens/removals.js`, `web/assets/css/app.css`.
- Mail kept on disk holds what brokers wrote, so it is closed to other accounts like the rest of the person's files.
