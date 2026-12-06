# Connecting an Outlook.com, Hotmail or Live mailbox

This guide covers the Microsoft side of connecting an Outlook.com, Hotmail or Live address to brokerbane: why a
password is not enough, how to register the app in Azure once, and how to connect a mailbox with it.

- **Using a brokerbane build that ships a Microsoft app?** Skip to [Connect your mailbox](#5-connect-your-mailbox).
- **Running your own build, or the maintainer?** Do every step. It takes about fifteen minutes, once.

## Why a password or app password does not work

Microsoft switched off password sign-in ("basic authentication") for mail apps on personal Outlook.com, Hotmail and
Live accounts on 16 September 2024. It counts app passwords as passwords. A mail app that tries one gets:

```
535 5.7.139 Authentication unsuccessful, basic authentication is disabled.
```

Apps now need a Microsoft sign-in token (OAuth2). To ask Microsoft for one, an app must be registered with Microsoft, and only the registration's ID, the **client ID**, goes into brokerbane. No secret is
created and no password is stored: you approve brokerbane on Microsoft's page with a short code, and brokerbane keeps
the resulting token in its vault, sealed with your instance password.

Classic Outlook for Windows is not affected because it is Microsoft's own app. Scripts that drive it work only on a
Windows PC with Outlook open, never on a server, so brokerbane signs in itself.

brokerbane sends and reads Outlook.com mail through **Microsoft Graph**, Microsoft's web API for mailboxes, not through
SMTP and IMAP. With a token, Microsoft still refuses IMAP to many personal mailboxes ("User is authenticated but not
connected") and has switched authenticated SMTP off on some. Graph works for both.

## 1. Get an Azure directory of your own

App registrations live in a directory (a "tenant"). A personal Microsoft account does not come with one, and signing in
to the Microsoft Entra admin center with it fails:

```
AADSTS50020: User account '…@outlook.com' from identity provider 'live.com' does not exist in tenant
'Microsoft Services' and cannot access the application … in that tenant.
```

"Microsoft Services" is where personal accounts land when they have no directory. You cannot be added to it, so do not
follow the message's advice to be added as an external user. Create your own directory instead:

1. Open a private browser window, so no other Microsoft session gets in the way.
2. Go to [portal.azure.com](https://portal.azure.com) and sign in with your personal Microsoft account.
3. If the portal says you have no subscription, start the **Azure free account** sign-up. It asks for a phone number
   and a card to check who you are. Registering an app is free; nothing in this guide creates a paid resource.
4. When the portal opens, type **App registrations** in the search bar. If it opens and **New registration** is
   available, you have a directory (usually called "Default Directory") and you are its administrator.

You do not need a subscription to keep the registration: it belongs to the directory, which stays when a free trial
ends.

## 2. Register the app

In **App registrations**, choose **New registration** and fill in:

| Field | Value | Why |
|---|---|---|
| Name | `brokerbane` | People see it on Microsoft's approval page. |
| Supported account types | **Personal Microsoft accounts only** | brokerbane signs in through Microsoft's endpoint for personal accounts (`/consumers`). The default, "Single tenant only", refuses every Outlook.com address. If personal-only is not offered, choose "Any Entra ID tenant + Personal Microsoft accounts". |
| Redirect URI | leave empty | The code sign-in does not return to a web address. |
| Service management reference | leave empty | |

Press **Register**.

## 3. Allow the code sign-in

brokerbane uses Microsoft's device code flow: it shows a code, and you type it on Microsoft's site on any device. That
flow is for "public clients", which have no secret.

1. Open **Authentication** (in newer layouts, its **Settings** tab).
2. Set **Allow public client flows** to **Yes**, and save.
3. Do not create a client secret or a certificate under **Certificates & secrets**. brokerbane never uses one, and a
   secret in a self-hosted app would be readable by anyone with the image.

## 4. Add the mail permissions

1. Open **API permissions** and choose **Add a permission**.
2. Choose **Microsoft Graph**, then **Delegated permissions**.
3. Tick these four and choose **Add permissions**:
   - `Mail.Send`: sending letters.
   - `Mail.Read`: reading replies. It is read-only, and brokerbane asks for it only when reading replies is ticked.
   - `User.Read`: the address of the account that approved, so brokerbane can show it.
   - `offline_access`: keeps the connection working without signing in every hour.
4. You do not need **Grant admin consent**. Each person approves the permissions for their own mailbox when they sign in.
5. If an earlier version of this guide had you add `SMTP.Send` or `IMAP.AccessAsUser.All`, you can remove them:
   brokerbane no longer uses them.

Then open **Overview** and copy the **Application (client) ID**, a value like `1234abcd-…`. It is not a secret.

Give it to brokerbane through the `BROKERBANE_MS_CLIENT_ID` environment variable:

- **Docker:** add `-e BROKERBANE_MS_CLIENT_ID=<client ID>` to `docker run`, or the same line under `environment:` in
  Compose.
- **From source:** set the variable before `brokerbane serve`. In PowerShell: `$env:BROKERBANE_MS_CLIENT_ID = '<client ID>'`.

Restart brokerbane after setting it. A build can also carry the ID in `brokerbane/oauth.py` (`SHIPPED_CLIENT_ID`), so
that its users skip steps 1 to 4.

## 5. Connect your mailbox

1. In brokerbane, open **Settings → Mailbox** and choose **Outlook.com** as the provider. For inbox tracking, tick
   **Also let brokerbane read replies in this mailbox** first: the permission to read is asked only then. Press
   **Connect with Microsoft**. IMAP does not need to be on in Outlook.com.
2. brokerbane shows a short code and the address [microsoft.com/devicelogin](https://microsoft.com/devicelogin). On any
   device, open the address, type the code, and sign in with the mailbox's Microsoft account.
3. Microsoft shows the app's name, an **unverified** label and the permissions. The label is normal for an app
   registered by its own operator. Approve.
4. Back in brokerbane, the mailbox shows as connected, with the account that signed in. If that account is not the
   mailbox's address, brokerbane says so: Graph sends from the account that approved, so letters would go out from it.
5. Use **Test the connection** to check sending and reading. It sends nothing and reads no message.
6. For inbox tracking, open **Settings → Replies**, choose the folder where brokers' replies arrive (**INBOX** if you
   did not make one), and turn tracking on. brokerbane only looks: it does not mark messages read, move or delete them.

A mailbox connected before brokerbane switched to Graph shows **Sign in again**. Its token was for SMTP and IMAP; connect
once more to approve the Graph permissions.

To disconnect, remove brokerbane at [account.live.com/consent/Manage](https://account.live.com/consent/Manage). The
stored token stops working at once.

## Troubleshooting

| Message | Meaning | What to do |
|---|---|---|
| `AADSTS50020 … does not exist in tenant 'Microsoft Services'` | Your account has no directory of its own. | Step 1. |
| `AADSTS50058: A silent sign-in request was sent but no user is signed in` | The admin center tried to reuse a session that is not there. | Sign in on the page, or use a private window. |
| `AADSTS700016: Application … was not found in the directory` | The client ID is mistyped, or the app was registered for a single tenant. | Check the ID; set the account type to personal accounts (step 2). |
| `AADSTS7000218: The request body must contain … 'client_assertion' or 'client_secret'` | Public client flows are off. | Step 3. |
| `5.7.139 … basic authentication is disabled` | Something tried a password. | Connect with Microsoft (step 5), not a password. |
| brokerbane shows **Sign in again** | The approval was revoked, Microsoft expired the token, or the connection dates from before Graph. | Press it and approve again. |
| The test says reading was not approved | The connection was made without reading replies ticked, or `Mail.Read` is missing from the registration. | Check step 4, tick reading, and connect again. |
| `MailboxNotEnabledForRESTAPI` | Microsoft has not enabled Graph for this mailbox, which happens with some old or inactive accounts. | Sign in to outlook.com once in a browser, wait a few minutes, and test again. If it persists, send letters by hand from the Outbox and paste replies on each request. |
| `User is authenticated but not connected` | Microsoft's IMAP refusing a signed-in app. brokerbane no longer uses IMAP for Outlook.com. | Update brokerbane and connect again. |
