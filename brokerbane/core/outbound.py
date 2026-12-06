"""Sending through your own mailbox: drafts on disk, and SMTP with an app password that is never saved."""

import contextlib
import email
import email.utils
import hashlib
import smtplib
import ssl
import time
from email.message import EmailMessage

from .. import mailboxes
from . import addresses, context, errors, storage


# The sending servers of the common providers, and how each one signs in, are in brokerbane/data/mail_providers.json
# (brokerbane/mailboxes.py); the tool picks the provider from your address, or from the one Settings chose.
SMTP_HELP = ('Sending from here uses your own free mailbox. Create an "app password" in your email account\'s security settings '
             '(the provider needs two-step sign-in turned on first), then run "send" and paste it when asked. It is never saved. '
             'For a provider it does not know, "send" asks for the sending server too (FDB_SMTP_HOST skips that question; add FDB_SMTP_PORT=465 if the server only takes encrypted connections there). No app password? Use the send page instead; it needs nothing.')


class PinChanged(errors.Oops):
    """A server that is trusted by its certificate's fingerprint (Proton Bridge) showed a different certificate."""

    def __init__(self, message, fingerprint):
        super().__init__(message)
        self.fingerprint = fingerprint


def catalogue(profile):
    """What the provider catalogue knows about this address: hosts, ports and security for the method chosen."""
    return mailboxes.servers(profile['email'], context.provider(), context.method())


def smtp_host(profile):
    return context.smtp_host() or catalogue(profile).get('smtp_host') or ''


def check_sign_in(profile):
    """Outlook.com, Hotmail and Live take only Microsoft's own sign-in (Modern Auth, OAuth2), never a password or an app
    password: https://support.microsoft.com/office/d088b986-291d-42b8-9564-9c414e2aa040 (issue 52). Say so before
    asking for a password the mailbox refuses whatever it is. With a Microsoft access token in the context it signs in."""
    if smtp_host(profile) in mailboxes.microsoft_smtp_hosts() and not context.oauth_token():
        raise errors.Oops('Outlook.com, Hotmail and Live mailboxes take only Microsoft\'s own sign-in, not a password or app password, '
                          + ('so connect the mailbox with Microsoft in Settings (mailbox), or sign in again if you did before. Until then use the Outbox, where each letter has a send-by-hand button.'
                             if context.current() is not None and context.current().service else
                             'so this tool cannot send or read mail there. Use the send page instead; it needs nothing.'))


def tls_context():
    """The checked connection: the server's certificate must be one a public authority signed. For a server trusted by
    fingerprint instead (Proton Bridge makes its own certificate) the check is the fingerprint, in `check_pin`."""
    if not context.pinned():
        return ssl.create_default_context()
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    tls.check_hostname, tls.verify_mode = False, ssl.CERT_NONE
    return tls


def fingerprint(der):
    return hashlib.sha256(der).hexdigest()


def check_pin(connection):
    """After the connection is encrypted and before any password is sent: the certificate must be the pinned one."""
    if not context.pinned():
        return
    pin = context.tls_pin()
    if not pin:
        raise errors.Oops('Proton Bridge\'s certificate is not trusted yet. Test the connection in Settings (mailbox) to record it first.')
    seen = fingerprint(connection.sock.getpeercert(binary_form=True))
    if seen != pin:
        raise PinChanged('Proton Bridge showed a different certificate from the one recorded, so nothing was sent and no password was given. '
                         'If you reinstalled or updated Bridge, confirm the new fingerprint in Settings (mailbox).', seen)


def xoauth2(user, token):
    """Sign in with a Microsoft access token (SASL XOAUTH2) in place of a password. A refusal comes as a challenge; the
    answer to it is an empty line, which makes the server give its final no."""
    return lambda challenge=None: '' if challenge else mailboxes.xoauth2(user, token)


def sign_in(server, profile, password):
    user, token = context.smtp_user() or profile['email'], context.oauth_token()
    if token:
        server.auth('XOAUTH2', xoauth2(user, token))
    else:
        server.login(user, password or context.password() or '')


def make_email(profile, to, subject, body, cte=None):
    message = EmailMessage()
    message['From'], message['To'], message['Subject'] = profile['email'], to, subject
    message.set_content(body, cte=cte)
    return message


def write_draft(profile, to, subject, body, ref, label):
    # A draft is written as plain text, with none of the quoted-printable "=" line breaks that some mail programs
    # misread, showing "eras=re" for "erasure" (issue 53). Mail the tool sends itself is still encoded for the wire.
    storage.outbox(ref + '-' + label + '.eml').write_bytes(bytes(make_email(profile, to, subject, body, '8bit')))
    return str(storage.outbox(ref + '-' + label + '.eml'))


@contextlib.contextmanager
def smtp_session(profile, password=None):
    """An encrypted, signed-in connection to your mailbox's sending server. The server's identity is checked before
    the password is given (by certificate, or for Proton Bridge by the pinned fingerprint)."""
    if catalogue(profile).get('method') == 'manual':
        raise errors.Oops('This mailbox cannot be used by other programs (no SMTP, IMAP or bridge), so its letters are sent by hand. Use the Outbox.')
    if not smtp_host(profile):
        raise errors.Oops('This tool does not know the sending server for ' + (addresses.email_domain(profile['email']) or 'your address') + '. Your provider\'s help pages list it (search its name and "SMTP server"). '
                   'Type it when "send" asks, or set FDB_SMTP_HOST to it. No server or app password? Use the send page instead; it needs nothing.')
    check_sign_in(profile)
    if context.graph():  # Outlook.com through Microsoft Graph: no SMTP server, the same letter (brokerbane/graph.py)
        from .. import graph
        with graph.GraphSender(context.oauth_token() or '') as server:
            yield server
        return
    host = smtp_host(profile)
    port = context.smtp_port(catalogue(profile).get('smtp_port') or 587)
    tls, implicit = tls_context(), port == 465 or context.smtp_ssl()  # 465 is encrypted from the first byte (SMTPS); 587 upgrades with STARTTLS
    with (smtplib.SMTP_SSL(host, port, local_hostname='localhost', timeout=60, context=tls) if implicit
          else smtplib.SMTP(host, port, local_hostname='localhost', timeout=60)) as server:  # your computer's name is never given; outlook.com also refuses some names
        if not implicit:
            server.starttls(context=tls)
        check_pin(server)
        sign_in(server, profile, password)
        yield server


def smtp_check(profile, password=None):
    """Sign in to the sending server and stop: nothing is sent. For the connection test in Settings."""
    with smtp_session(profile, password):
        return True


def reply_to(profile):
    """The Reply-To for a letter sent through the mailbox: the sender's address with +brokerbane before the @, only where
    the person turned it on and the provider's catalogue entry says it delivers sub-addresses to the same mailbox."""
    if not context.reply_plus():
        return None
    provider = mailboxes.get(context.provider()) or mailboxes.for_email(profile['email'])
    return addresses.plus_address(profile['email']) if provider and provider['plus_addressing'] else None


def slow_down(profile, refused):
    """Whether a refusal of the recipient is the provider's "slow down" (421, 4.7.x, spam or limit wording) rather than a dead address."""
    provider = mailboxes.get(context.provider()) or mailboxes.for_email(profile['email'])
    answers = [str(code) + ' ' + (text.decode('utf-8', 'replace') if isinstance(text, bytes) else str(text)) for code, text in refused.recipients.values()]
    return any(mailboxes.throttled(provider['id'] if provider else None, answer) for answer in answers)


def smtp_send(profile, items, password=None, sent=lambda item, bounced=False: None, limit=None):
    """Send through your own mailbox. The password is read from the environment or asked for, and never saved.
    The connection is encrypted and the server's identity is checked before the password is given.
    `sent` is called after each email the server accepts, so a failure half way never causes a second copy,
    and with bounced=True for one whose address the server says does not exist; the rest still go.
    `limit` sends no more than that many: brokerbane's service sends one letter a time on its own pacing and so never
    waits here, while the command line, with no limit, still pauses 2 seconds between letters."""
    with smtp_session(profile, password) as server:
        for number, item in enumerate(items if limit is None else items[:limit]):
            if number:
                time.sleep(2)  # no need to look like the spammers we are writing to
            message = make_email(profile, item['to'], item['subject'], item['body'])
            # A mail app adds these to a draft; sent from here they are ours to add. Without them mail is spam or refused.
            # The Message-ID uses the sender's own domain, so the computer's name is never given.
            message['Date'], message['Message-ID'] = email.utils.formatdate(), email.utils.make_msgid(domain=profile['email'].rsplit('@', 1)[-1])
            if reply_to(profile):
                message['Reply-To'] = reply_to(profile)
            try:
                server.send_message(message)
                sent(item)
            except smtplib.SMTPRecipientsRefused as refused:
                if slow_down(profile, refused):
                    raise  # "slow down" is not "no such address": nothing is recorded, and the letter waits
                sent(item, bounced=True)


def explain(problem):
    return 'Your email provider refused that password. It wants an app password, not your normal one. ' + SMTP_HELP if isinstance(problem, smtplib.SMTPAuthenticationError) else 'That did not work: ' + str(problem)
