## 1. Keep

- [x] 1.1 `core/inbound.py`: keep each matched mail in `replies/`, named by content, and list it on the request
- [x] 1.2 Each check result names the mail it came from

## 2. Show

- [x] 2.1 `mailview.py`: a safe page (content policy, `<base target="_blank">`, scripts and frames taken out; text with links) and the list of links
- [x] 2.2 Engine and route: a request's replies, and one reply only for its own request
- [x] 2.3 Request page: the replies, a sandboxed frame, the links

## 3. Check

- [x] 3.1 Tests: kept and listed, links, no script or remote fetch in the page, another request's mail refused
- [x] 3.2 Open a real reply in the dashboard and follow a link

## 4. Privacy-request services

- [x] 4.1 Mail from a privacy-request service (OneTrust and others) matched to the one open request whose broker it names; acted on only when it names the request
- [x] 4.2 Tests: matched and listed, acted on with the reference, two possible brokers left alone
- [x] 4.3 Rerun on the real mailbox: ActivImpact's OneTrust mail is kept with its request
