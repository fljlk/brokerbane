"""Reading replies straight from your own mailbox, read-only, with the same app password as sending."""

import contextlib
import email
import email.policy
import hashlib
import html
import imaplib
import re
import socket
import ssl
import time

from .. import mailboxes
from . import addresses, clock, context, errors, outbound, person, records, replies, storage


def imap_host(profile):  # the catalogue knows the reading server; for a provider it does not, it is the sending server's twin: smtp.example.com, imap.example.com
    outbound.check_sign_in(profile)
    known = outbound.catalogue(profile)
    host = context.imap_host() or known.get('imap_host') or ('' if known else outbound.smtp_host(profile).replace('smtp', 'imap', 1))
    if not host:
        raise errors.Oops('I do not know your provider\'s mail server. Set FDB_IMAP_HOST, or paste replies with "reply".')
    return host


def quote_folder(name):
    """A folder name as IMAP wants it on the wire: bare when it is plain, quoted when it has a space or other punctuation."""
    return name if re.fullmatch(r'[A-Za-z0-9._/-]+', name) else '"' + name.replace(chr(92), chr(92) * 2).replace('"', chr(92) + '"') + '"'


def missing_folder(name):
    return ('The folder "' + name + '" is not in your mailbox, so nothing was read. Create the folder and the filter that moves broker replies into it '
            '(Settings, Inbox tracking shows the steps), or choose INBOX there. Nothing was created for you.')


MAILBOX_WAIT = 120  # seconds of silence from the mail server before the run gives up


def reach(connect, host, port=None):
    """The connection to your mailbox, with a limit on how long the server may stay silent. One run works at a time, so
    a server that never answers must not hold up every run after it. `port` is given only when it is not the usual one."""
    before = socket.getdefaulttimeout()
    socket.setdefaulttimeout(MAILBOX_WAIT)  # the connection made now keeps this limit for as long as it lives
    try:
        return connect(host, ssl_context=outbound.tls_context()) if port is None else connect(host, port, ssl_context=outbound.tls_context())
    finally:
        socket.setdefaulttimeout(before)


def starttls_connect(host, port=1143, ssl_context=None):
    """A connection that starts in the clear and is upgraded before anything is sent (Proton Bridge, port 1143)."""
    box = imaplib.IMAP4(host, port)
    box.starttls(ssl_context=ssl_context)
    return box


@contextlib.contextmanager
def imap_session(profile, password=None, connect=imaplib.IMAP4_SSL):
    """A signed-in connection to your mailbox's reading server: encrypted and checked first (by certificate, or for
    Proton Bridge by the pinned fingerprint), then the app password, or a Microsoft access token (XOAUTH2). An Outlook.com
    mailbox is read through Microsoft Graph instead, which answers the same calls (brokerbane/graph.py)."""
    if context.graph():
        from .. import graph
        outbound.check_sign_in(profile)
        with graph.GraphMailbox(context.oauth_token() or '') as box:
            yield box
        return
    host, port = imap_host(profile), context.imap_port() or outbound.catalogue(profile).get('imap_port')
    starttls = (context.imap_security() or outbound.catalogue(profile).get('imap_security')) == 'starttls'
    with reach(starttls_connect if starttls else connect, host, port if starttls or port not in (None, 993) else None) as box:
        outbound.check_pin(box)
        user, token = context.smtp_user() or profile['email'], context.oauth_token()
        if token:
            answers = iter([mailboxes.xoauth2(user, token).encode('ascii')])  # a refusal comes back as a challenge, answered with an empty line
            box.authenticate('XOAUTH2', lambda challenge: next(answers, b''))
        else:
            box.login(user, password or context.password() or '')
        yield box


def imap_check(profile, password=None, connect=None):
    """Sign in to the reading server and look at the mailbox's name, read-only: nothing is read or changed. For the connection test."""
    with imap_session(profile, password, connect or imaplib.IMAP4_SSL) as box:
        box.select('INBOX', readonly=True)
        return True


def imap_day(stamp):
    """The day before a moment, as a mail server's search wants it, such as 28-Nov-2026, whatever language the computer
    speaks. A server searches by its own date for a message, in its own timezone (RFC 3501, 6.4.4), so a bounce that came
    minutes after an evening letter can carry an earlier date than the letter's. Starting a day early misses nothing."""
    moment = time.gmtime(stamp - clock.DAY)
    return '%02d-%s-%d' % (moment.tm_mday, 'Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec'.split()[moment.tm_mon - 1], moment.tm_year)


# Mail domains anyone can sign up at: a reply from one says nothing about which broker sent it.
SHARED_MAIL = {'mail.com', 'zoho.com', 'yandex.com'} | mailboxes.all_domains()
CLOSED = ('done', 'no_record', 'refused', 'bounced')
# Privacy-request services many brokers answer through: the mail comes from the service's domain, with the broker's name
# in the sender's name or the subject, and often without the reference.
PLATFORMS = ('onetrust.com', 'transcend.io', 'ketch.com', 'securiti.ai', 'trustarc.com', 'osano.com', 'datagrail.io',
             'mineos.ai', 'truyo.com', 'privacy-center.org', 'wirewheel.io', 'didomi.io', 'usercentrics.com')
LEGAL_FORMS = re.compile(r'\b(?:l\.?l\.?c|inc|incorporated|ltd|limited|corp|corporation|co|company|gmbh|ag|s\.?a\.?r?\.?l?|b\.?v|n\.?v|plc|pte|oy|s\.?p\.?a|s\.?l\.?u?|l\.?p|llp|kg|holdings?|group|and its subsidiaries and affiliates)\b\.?', re.I)


def platform(sender):
    """The privacy-request service a mail came through, if any (its domain or a subdomain of it)."""
    domain = sender.split('@')[-1].lower()
    return next((p for p in PLATFORMS if domain == p or domain.endswith('.' + p)), None)


def broker_key(name):
    """A broker's name as it is written in mail: without its legal form and punctuation ("ActivImpact, LLC" -> "activimpact")."""
    return ' '.join(re.sub(r'[^\w]+', ' ', LEGAL_FORMS.sub(' ', str(name or '').lower())).split())


def named_request(text, state, open_refs):
    """The one open request whose broker the text names (a privacy service's sender name and subject), else None."""
    words = ' ' + ' '.join(re.sub(r'[^\w]+', ' ', str(text).lower()).split()) + ' '
    found = {ref for ref in open_refs if len(key := broker_key(state['brokers'][state['requests'][ref]['broker']]['name'])) >= 4 and ' ' + key + ' ' in words}
    return found.pop() if len(found) == 1 else None


def notice_text(message, full):
    """Everything a delivery-failure notice says, for finding the server's diagnostic wherever the notice put it: the
    machine-readable delivery-status part, and the HTML part with its tags taken out."""
    pieces = [full]
    for piece in message.walk():
        if piece.get_content_type() == 'message/delivery-status':
            pieces += [str(block) for block in piece.get_payload()] if piece.is_multipart() or isinstance(piece.get_payload(), list) else [str(piece.get_payload(decode=True) or b'', 'utf-8', 'replace')]
        elif piece.get_content_type() == 'text/html':
            pieces.append(html.unescape(re.sub(r'<[^>]+>', '', str(piece.get_content()))))
    return ' '.join(pieces)


MAIL_ID = re.compile(r'^[0-9a-f]{16}$')


def keep_mail(request, raw):
    """Keep a reply's mail as it arrived, beside the person's other files, so it can be read in full later with its
    links. Named by its content: the same mail read twice is kept once."""
    ident = hashlib.sha256(raw).hexdigest()[:16]
    folder = storage.home() / 'replies'
    folder.mkdir(exist_ok=True)
    storage.only_you(folder, 0o700)
    path = folder / (ident + '.eml')
    if not path.exists():
        path.write_bytes(raw)
        storage.only_you(path, 0o600)
    if ident not in request.setdefault('mails', []):
        request['mails'].append(ident)
    return ident


def kept_mail(ident):
    """The raw mail kept under that name, or None."""
    if not MAIL_ID.match(str(ident or '')):
        return None
    path = storage.home() / 'replies' / (ident + '.eml')
    return path.read_bytes() if path.is_file() else None


def blocking_provider(profile, text):
    """The person's own mail provider, when a bounce is that provider refusing to send (Outlook's OutboundSpamException
    after too many letters at once, a "slow down") rather than the broker's address failing; else None."""
    provider = mailboxes.get(context.provider()) or mailboxes.for_email(profile['email'])
    return provider if provider and mailboxes.throttled(provider['id'], text) else None


def requeued_before(request):
    """Whether this letter already went back to the queue once for "not delivered". Graph's copy of a notice can keep
    only a bare status that a dead domain shares with a block, so a second one for the same letter is read as a bounce:
    sending it again and again would never reach anyone."""
    return any(' Not delivered: ' in line for line in request.get('log', []))


def not_delivered(state, profile, ref, broker, provider):
    """Nothing reached the broker: their address is fine, and the letter goes back to the queue, to go out on the pacing
    with a fresh legal clock. A request that has moved on since (an answer, a form) is left as it is."""
    request = state['requests'][ref]
    why = provider['name'] + ' refused to send it from your mailbox, usually after too many letters at once'
    if request['state'] != 'sent' or request.get('via') == 'form':
        return {'ref': ref, 'broker': broker['name'], 'kind': 'not_delivered', 'answer': None,
                'meaning': 'A letter to them was not delivered: ' + why + '. The request has moved on since, so nothing changed.'}
    request.update(state='draft', sent_at=0, due_at=0, draft=outbound.write_draft(profile, broker['email'], request['subject'], request['body'], ref, 'request'))
    records.log(request, 'Not delivered: ' + why + '. Back in the queue.')
    unblock = provider.get('unblock') or {}
    return {'ref': ref, 'broker': broker['name'], 'kind': 'not_delivered', 'answer': None,
            'meaning': 'Your letter never reached them: ' + why + '. Their address is fine. The letter is back in the queue and goes out again on the pacing.'
                       + (' If sending stays refused, ' + unblock['label'] + ' can lift the block: ' + unblock['url'] + '.' if unblock.get('url') else '')}


def inbox(state, password=None, connect=imaplib.IMAP4_SSL):
    """Read the brokers' replies straight from your own mailbox, the way a mail app does: this computer to your
    provider, nobody in between. It only looks, it changes nothing there, and it asks only for mail about your requests:
    mail whose subject carries one of your references, bounces, whose copy of your letter carries one, and mail from the
    domain of a broker with an open request, when no other open request shares that domain, since many brokers write
    back without the reference; all of it from the day the letter went out. It asks the server once for the list and
    once for the senders and subjects, and downloads only the messages it reads. A reply is acted on only when it comes from the broker's
    own mail domain and names the request, or is a bounce that names the address the letter goes to now and says the
    letter failed. Mail from the broker's domain that does not name the request, such as a receipt from a company you
    are also a customer of, is listed for you to read and changes nothing."""
    profile, out, seen = person.need_profile(state), [], set(state.get('read', []))
    mine = {address.lower() for address in person.own_emails(profile)}
    sent = {ref: r for ref, r in state['requests'].items() if r['sent_at'] and r['state'] != 'draft'}
    domains = {}
    for ref, request in sent.items():
        domain = state['brokers'][request['broker']].get('email', '').split('@')[-1]
        if domain and request['state'] not in CLOSED and domain not in SHARED_MAIL | {a.split('@')[-1] for a in mine}:
            domains.setdefault(domain, []).append(ref)
    # A forwarding mailbox is signed in to as itself, and its own address counts as the person's. A reply a filter forwards
    # there keeps the broker as its sender and is read as any reply is; one the person forwards by hand comes from the
    # person's own address, so it is listed for them and changes nothing.
    box_profile = {**profile, 'email': context.read_as() or profile['email']}
    hand_forwards = set(mine) if context.read_as() else set()
    mine |= {context.read_as().lower()} if context.read_as() else set()
    try:
        with imap_session(box_profile, password, connect) as box:
            for folder in context.folders():
                # Only the folders chosen for inbox tracking, opened read-only (EXAMINE): nothing is marked read, and a folder
                # that is not there is reported, never created.
                opened = box.select(quote_folder(folder), readonly=True)
                if opened and opened[0] != 'OK':
                    out.append({'ref': '', 'broker': '', 'kind': 'missing_folder', 'folder': folder, 'answer': None, 'meaning': missing_folder(folder)})
                    continue
                # One search for everything since the first letter went out, and three header lines of each; the matching is
                # done here. Two requests to the server however many letters are out, and a message read before is not
                # downloaded again. Nothing that came before a letter is an answer to it.
                first = min((r['sent_at'] for r in sent.values()), default=0)
                numbers = (box.search(None, 'SINCE', imap_day(first))[1][0] or b'').split() if sent else []
                wanted = []
                for start in range(0, len(numbers), 500):
                    for item in box.fetch(b','.join(numbers[start:start + 500]), '(INTERNALDATE BODY.PEEK[HEADER.FIELDS (FROM SUBJECT MESSAGE-ID)])')[1]:
                        if not isinstance(item, tuple):  # a server may slip another message's flag change in
                            continue
                        head, arrived = email.message_from_bytes(item[1], policy=email.policy.default), imaplib.Internaldate2tuple(item[0])
                        sender, number = addresses.clean_email(head['From']), item[0].split()[0]
                        if (head['Message-ID'] or '').strip() in seen:
                            continue
                        if sender in mine:
                            ref = next((r for r in re.findall(r'req-[0-9a-f]{8}', str(head['Subject']).lower()) if r in sent), None)
                            if ref and sender in hand_forwards:
                                wanted.append((ref, number, 'forwarded'))
                            continue
                        # Most precise first: a reference in the subject, then a bounce, whose copy of the letter carries one,
                        # then the domain of a broker with an open request that no other open request shares, since many
                        # brokers write back without the reference, from the day before its letter went out.
                        ref = next((r for r in re.findall(r'req-[0-9a-f]{8}', str(head['Subject']).lower()) if r in sent), None)
                        refs = [r for r in domains.get(sender.split('@')[-1], []) if not arrived or time.mktime(arrived) >= sent[r]['sent_at'] - clock.DAY]
                        if ref or sender.split('@')[0] in ('mailer-daemon', 'postmaster') or len(refs) == 1:
                            wanted.append((ref, number, 'subject') if ref else (None, number, 'bounce') if not refs else (refs[0], number, 'domain'))
                        elif platform(sender):  # a privacy service writing for a broker: its name says which
                            open_refs = [r for r, q in sent.items() if q['state'] not in CLOSED and (not arrived or time.mktime(arrived) >= q['sent_at'] - clock.DAY)]
                            named = named_request(str(head['From']) + ' ' + str(head['Subject']), state, open_refs)
                            if named:
                                wanted.append((named, number, 'platform'))
                for ref, number, how in wanted:
                    raw = next((item[1] for item in box.fetch(number, '(BODY.PEEK[])')[1] if isinstance(item, tuple)), None)
                    if raw is None:  # a server may send no body: try again next time
                        continue
                    message = email.message_from_bytes(raw, policy=email.policy.default)
                    sender, part = addresses.clean_email(message['From']), message.get_body(('plain', 'html'))
                    body = part.get_content() if part else ''
                    stable = '\0'.join(str(v or '') for v in (message['From'], message['Date'], message['Subject'], body))
                    ident = (message['Message-ID'] or '').strip() or ('sha256:' + hashlib.sha256(stable.encode('utf-8') if stable.strip('\0') else raw).hexdigest())
                    full = (raw.decode('utf-8', 'replace') + ' '.join(str(piece.get_content()) for piece in message.walk() if piece.get_content_maintype() == 'text')).lower()  # decoded, so no line break splits an address
                    bounce = how == 'bounce' or sender.split('@')[0] in ('mailer-daemon', 'postmaster') or any(piece.get_content_type() == 'message/delivery-status' for piece in message.walk())
                    if ref is None:  # a bounce carries a copy of the letter's headers, and so its reference, in a part of its own
                        ref = next((r for r in re.findall(r'req-[0-9a-f]{8}', full) if r in sent), '')
                    if ident in seen or sender in mine and how != 'forwarded':
                        continue
                    seen.add(ident)  # downloaded once, read once: a bounce of other mail, or of an old address, is not fetched again
                    if not ref:
                        continue
                    broker = state['brokers'][sent[ref]['broker']]
                    if how == 'forwarded':
                        text = str(message['Subject'] or '') + chr(10) + (html.unescape(re.sub(r'<[^>]+>', ' ', body)) if part and part.get_content_subtype() == 'html' else body)
                        out.append({'ref': ref, 'broker': broker['name'], 'kind': 'forwarded', 'reads_as': replies.classify(text), 'subject': str(message['Subject']), 'answer': None,
                                    'meaning': 'You forwarded this by hand, so it comes from your own address and I cannot tell it is the broker\'s reply: I changed nothing. Read it yourself; if it is theirs, paste it with "reply". A filter that forwards automatically keeps the broker as the sender, and is read for you.'})
                        out[-1]['mail'] = keep_mail(state['requests'][ref], raw)
                        continue
                    # A bounce counts only if it names the address the letter goes to now, wherever it was found: a letter sent
                    # again to a corrected address has not bounced. A server still trying ("Action: delayed") has not given up.
                    if bounce and (broker.get('email') or '\0').lower() not in full:
                        continue
                    before, mail = len(out), keep_mail(state['requests'][ref], raw)
                    text = str(message['Subject'] or '') + '\n' + (html.unescape(re.sub(r'<[^>]+>', ' ', body)) if part and part.get_content_subtype() == 'html' else body)
                    actions = re.findall(r'^action:\s*([a-z]+)', full, re.M)
                    if bounce and actions and 'failed' not in actions:
                        out.append({'ref': ref, 'broker': broker['name'], 'kind': 'delayed', 'answer': None, 'meaning': 'Your mail server has not delivered the letter yet and is still trying. Nothing changed; if it gives up, that bounce will be read.'})
                    elif bounce and not requeued_before(state['requests'][ref]) and (provider := blocking_provider(profile, notice_text(message, full))):
                        out.append(not_delivered(state, profile, ref, broker, provider))
                    elif platform(sender) and not bounce:
                        # Written through a privacy service for the broker: acted on when it names the request, listed otherwise.
                        if ref in full:
                            out.append(replies.read_reply(state, ref, text))
                        else:
                            out.append({'ref': ref, 'broker': broker['name'], 'kind': 'unconfirmed', 'reads_as': replies.classify(text), 'subject': str(message['Subject']), 'answer': None,
                                        'meaning': 'Mail came through ' + platform(sender) + ', a privacy-request service brokers use, in ' + broker['name'] + '\'s name, but it does not name your request, so I changed nothing. Open it on the request\'s page: it may ask you to confirm or to use a link. If it answers your request, paste it with "reply".'})
                    elif how == 'domain' and not bounce and ref not in full:
                        out.append({'ref': ref, 'broker': broker['name'], 'kind': 'unconfirmed', 'reads_as': replies.classify(text), 'subject': str(message['Subject']), 'answer': None,
                                    'meaning': 'Mail came from ' + sender + ', the broker\'s own domain, but it does not name your request, so I changed nothing: it could be about something else, such as an account you hold with them. Read it yourself; if it answers your request, paste it with "reply".'})
                    elif bounce or addresses.email_domain(sender) and addresses.email_domain(sender) == addresses.email_domain(broker.get('email')):
                        out.append(replies.read_reply(state, ref, text))
                    else:
                        out.append({'ref': ref, 'broker': broker['name'], 'kind': 'stranger', 'answer': None, 'meaning': 'A reply came from ' + (sender or 'an unknown address') + ', which is not the broker\'s own address, so I changed nothing. Read it yourself; if it is theirs, paste it with "reply".'})
                    for item in out[before:]:
                        item['mail'] = mail
    except imaplib.IMAP4.error as problem:
        if context.graph():
            raise errors.Oops('Microsoft said no when reading your mailbox (' + str(problem)[:160] + '). Connect the mailbox again in Settings, with reading replies ticked.')
        raise errors.Oops('Your mailbox said no (' + str(problem)[:120] + '). It wants an app password, and mail-app access (IMAP) switched on in your email settings.')
    state['read'] = sorted(seen)
    return out
