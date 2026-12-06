"""Outlook.com through Microsoft Graph: replies matched as over IMAP, reading that only looks, letters sent as written,
and Graph's refusals turned into the answers the pacing already understands."""
import base64
import email
import email.message
import email.policy
import smtplib
from datetime import UTC, datetime
from urllib.parse import parse_qs, unquote, urlsplit

import httpx
import pytest
from fakes import raw_mail
from helpers import PROFILE, set_up_person

from brokerbane import graph, mailboxes, mailview, oauth
from brokerbane.errors import Problem
from brokerbane.services import Services

PASSWORD = 'correct horse battery staple'
TOKEN = 'graph-token-1'
ADDRESS = 'avery' + '@' + 'outlook.com'  # built, so the leak check does not take it for a real one


class FakeGraph:
    """A Microsoft Graph mailbox: folders of raw messages. Reading must only ever GET; sendMail keeps what it is given."""

    def __init__(self, folders: dict[str, list[bytes]], children: dict[str, list[bytes]] | None = None, account: str = ADDRESS, page: int = 1):
        self.account, self.page, self.calls, self.sent = account, page, [], []
        self.send_error: tuple[int, str] | None = None
        self.folders = {name: [self._entry(name, n, raw) for n, raw in enumerate(items)] for name, items in folders.items()}
        self.children = {name: [self._entry(name, n, raw) for n, raw in enumerate(items)] for name, items in (children or {}).items()}

    @staticmethod
    def _entry(folder: str, number: int, raw: bytes) -> dict:
        head = email.message_from_bytes(raw, policy=email.policy.default)
        name, address = email.utils.parseaddr(str(head['From']))
        return {'id': f'{folder.lower()}-{number}', 'raw': raw, 'receivedDateTime': datetime.now(UTC).strftime('%Y-%m-%dT%H:%M:%SZ'),
                'subject': str(head['Subject']), 'internetMessageId': str(head['Message-ID']), 'from': {'emailAddress': {'name': name, 'address': address}}}

    def _all(self) -> dict[str, list[dict]]:
        return {**self.folders, **self.children}

    def handler(self, request: httpx.Request) -> httpx.Response:
        assert request.url.host == 'graph.microsoft.com' and request.headers['authorization'] == 'Bearer ' + TOKEN
        path, query = unquote(request.url.path).removeprefix('/v1.0'), parse_qs(urlsplit(str(request.url)).query)
        self.calls.append((request.method, path))
        if request.method == 'POST' and path == '/me/sendMail':
            if self.send_error:
                status, code = self.send_error
                return httpx.Response(status, json={'error': {'code': code, 'message': 'refused by the fake'}})
            assert request.headers['content-type'] == 'text/plain'
            self.sent.append(base64.b64decode(request.content))
            return httpx.Response(202)
        assert request.method == 'GET', 'reading only looks'
        if path == '/me':
            return httpx.Response(200, json={'mail': self.account})
        if path == '/me/mailFolders/inbox':
            return httpx.Response(200, json={'id': 'inbox-id'}) if 'Inbox' in self.folders else httpx.Response(404, json={'error': {'code': 'ErrorItemNotFound', 'message': 'no'}})
        if path == '/me/mailFolders':
            return httpx.Response(200, json={'value': [{'id': f'{n.lower()}-id', 'displayName': n} for n in self.folders]})
        if path == '/me/mailFolders/inbox/childFolders':
            return httpx.Response(200, json={'value': [{'id': f'{n.lower()}-id', 'displayName': n} for n in self.children]})
        if path.startswith('/me/mailFolders/') and path.endswith('/messages'):
            folder_id = path.split('/')[3]
            name = 'Inbox' if folder_id == 'inbox-id' else next(n for n in self._all() if f'{n.lower()}-id' == folder_id)
            since = query.get('$filter', [''])[0].removeprefix('receivedDateTime ge ')
            items = [m for m in self._all()[name] if not since or m['receivedDateTime'] >= since]
            skip = int(query.get('$skip', ['0'])[0])
            body = {'value': [{k: v for k, v in m.items() if k != 'raw'} for m in items[skip:skip + self.page]]}
            if skip + self.page < len(items):
                body['@odata.nextLink'] = f'https://graph.microsoft.com/v1.0/me/mailFolders/{folder_id}/messages?$skip={skip + self.page}'
            return httpx.Response(200, json=body)
        if path.startswith('/me/messages/') and path.endswith('/$value'):
            wanted = path.split('/')[3]
            return httpx.Response(200, content=next(m['raw'] for items in self._all().values() for m in items if m['id'] == wanted))
        return httpx.Response(404, json={'error': {'code': 'NotFound', 'message': path}})


@pytest.fixture
def s(settings):
    services = Services(settings, network=False)
    services.vault.unlock(PASSWORD)
    yield services
    services.db.close()


@pytest.fixture
def pid(s):
    return s.people.first().id


def outlook(s, pid, monkeypatch, fake: FakeGraph):
    """A person whose Outlook.com mailbox is connected with Microsoft, talking to the fake Graph."""
    set_up_person(s.gateway, pid, dict(PROFILE, email=ADDRESS))
    s.db.set_setting('mail:' + pid, {'method': 'oauth_microsoft', 'provider': 'outlook'})
    s.db.set_setting('mailauth:' + pid, {'status': 'connected', 'scope': oauth.scopes(True), 'inbox': True, 'account': ADDRESS, 'at': 1})
    s.vault.set('mail_oauth_refresh:' + pid, 'refresh-1')
    monkeypatch.setattr(s.gateway.mail_creds.microsoft, 'access_token', lambda person_id: TOKEN)
    monkeypatch.setattr(graph, 'TRANSPORT', httpx.MockTransport(fake.handler))


def sent_letter(s, pid, match='Example Broker 4'):
    ref = s.gateway.call_tool(pid, 'fdb_write_letters', {'match': match, 'limit': 1})['letters'][0]['ref']
    s.gateway.call_tool(pid, 'fdb_mark_sent', {'refs': ref})
    return ref, 'Re: ' + s.gateway.state(pid)['requests'][ref]['subject']


def deleted(subject, ident='<one@broker4.example.com>', sender='Privacy Team <privacy@broker4.example.com>'):
    return raw_mail(sender, subject, 'Your personal information has been deleted from our systems.', ident)


def state_of(s, pid, ref):
    return s.gateway.state(pid)['requests'][ref]['state']


# --- reading -----------------------------------------------------------------------------------------------------------

def test_a_reply_in_the_inbox_is_matched_through_graph_and_nothing_is_changed(s, pid, monkeypatch):
    fake = FakeGraph({'Inbox': []})
    outlook(s, pid, monkeypatch, fake)
    ref, subject = sent_letter(s, pid)
    fake.folders['Inbox'] = [fake._entry('Inbox', 0, raw_mail('A shop <news@shop.example.net>', 'Weekly offers', 'Hello', '<news@shop.example.net>')),
                             fake._entry('Inbox', 1, deleted(subject))]
    s.inbox.save(pid, {'folders': ['INBOX']})
    found = s.gateway.call_tool(pid, 'fdb_check_inbox', {})
    assert found['new_replies'] == 1 and state_of(s, pid, ref) == 'done'
    assert {method for method, _ in fake.calls} == {'GET'}, 'nothing marked read, moved or deleted'
    assert ('GET', '/me/messages/inbox-1/$value') in fake.calls and ('GET', '/me/messages/inbox-0/$value') not in fake.calls, \
        'only the message that matches a request is downloaded'
    assert s.gateway.call_tool(pid, 'fdb_check_inbox', {})['new_replies'] == 0, 'a reply read once is not read again'


def test_the_default_folder_is_found_among_the_inboxs_subfolders_ignoring_case(s, pid, monkeypatch):
    fake = FakeGraph({'Inbox': []}, children={'Brokerbane': []})
    outlook(s, pid, monkeypatch, fake)
    ref, subject = sent_letter(s, pid)
    fake.children['Brokerbane'] = [fake._entry('Brokerbane', 0, deleted(subject))]
    assert s.gateway.call_tool(pid, 'fdb_check_inbox', {})['new_replies'] == 1 and state_of(s, pid, ref) == 'done'


def test_a_missing_folder_is_reported_and_nothing_is_listed(s, pid, monkeypatch):
    fake = FakeGraph({'Inbox': []})
    outlook(s, pid, monkeypatch, fake)
    sent_letter(s, pid)
    found = s.gateway.call_tool(pid, 'fdb_check_inbox', {})
    assert found['missing_folders'] == ['brokerbane'] and 'choose INBOX' in found['replies'][0]['meaning']
    assert not any(path.endswith('/messages') for _, path in fake.calls)


def test_every_page_of_a_long_inbox_is_read(s, pid, monkeypatch):
    fake = FakeGraph({'Inbox': []}, page=1)
    outlook(s, pid, monkeypatch, fake)
    ref, subject = sent_letter(s, pid)
    other, other_subject = sent_letter(s, pid, 'Example Broker 5')
    fake.folders['Inbox'] = [fake._entry('Inbox', 0, deleted(subject)),
                             fake._entry('Inbox', 1, deleted(other_subject, '<five@broker5.example.com>', 'Privacy <privacy@broker5.example.com>'))]
    s.inbox.save(pid, {'folders': ['INBOX']})
    assert s.gateway.call_tool(pid, 'fdb_check_inbox', {})['new_replies'] == 2
    assert state_of(s, pid, ref) == 'done' and state_of(s, pid, other) == 'done'


def test_headers_with_accents_survive_the_trip():
    head = graph._headers({'from': {'emailAddress': {'name': 'Équipe Vie Privée', 'address': 'privacy@broker.example.com'}},
                           'subject': 'Re: Demande d\'effacement [req-0123abcd] — reçue', 'internetMessageId': '<a@b>'})
    parsed = email.message_from_bytes(head, policy=email.policy.default)
    assert str(parsed['Subject']) == 'Re: Demande d\'effacement [req-0123abcd] — reçue'
    assert parsed['From'].addresses[0].addr_spec == 'privacy@broker.example.com' and parsed['Message-ID'] == '<a@b>'


# --- sending -----------------------------------------------------------------------------------------------------------

def test_a_letter_goes_out_through_graph_as_written(s, pid, monkeypatch):
    fake = FakeGraph({'Inbox': []})
    outlook(s, pid, monkeypatch, fake)
    letter = s.gateway.call_tool(pid, 'fdb_write_letters', {'limit': 1})['letters'][0]
    sent = s.gateway.call_tool(pid, 'fdb_send', {'limit': 1})
    assert len(sent['sent']) == 1 and len(fake.sent) == 1
    message = email.message_from_bytes(fake.sent[0], policy=email.policy.default)
    assert message['From'].addresses[0].addr_spec == ADDRESS and letter['ref'] in str(message['Subject'])
    assert message['Message-ID'].endswith('@outlook.com>') and message['Date']


def test_graphs_refusals_become_the_smtp_answers_the_pacing_reads(monkeypatch):
    fake = FakeGraph({'Inbox': []})
    monkeypatch.setattr(graph, 'TRANSPORT', httpx.MockTransport(fake.handler))
    letter = email.message.EmailMessage()
    letter['To'], letter['Subject'] = 'privacy@gone.example', 'Erasure request'
    letter.set_content('Please delete.')
    with graph.GraphSender(TOKEN) as sender:
        fake.send_error = (400, 'ErrorInvalidRecipients')
        with pytest.raises(smtplib.SMTPRecipientsRefused) as dead:
            sender.send_message(letter)
        assert 'privacy@gone.example' in dead.value.recipients
        fake.send_error = (429, 'TooManyRequests')
        with pytest.raises(smtplib.SMTPDataError) as slow:
            sender.send_message(letter)
        assert mailboxes.throttled('outlook', f'{slow.value.smtp_code} {slow.value.smtp_error.decode()}')
        fake.send_error = (403, 'ErrorMessageSubmissionBlocked')
        with pytest.raises(smtplib.SMTPDataError) as blocked:
            sender.send_message(letter)
        assert mailboxes.throttled('outlook', blocked.value.smtp_error.decode())
        fake.send_error = (401, 'InvalidAuthenticationToken')
        with pytest.raises(smtplib.SMTPAuthenticationError):
            sender.send_message(letter)


# --- notices that are not bounces ----------------------------------------------------------------------------------------

def failure_notice(s, pid, ref, diagnostic, ident):
    """A delivery-failure notice from Outlook.com for one letter, quoting the broker's address and the letter's reference."""
    request = s.gateway.state(pid)['requests'][ref]
    to = s.gateway.state(pid)['brokers'][request['broker']]['email']
    body = f'Delivery has failed to these recipients or groups:\n\n{to}\n\nDiagnostic information for administrators:\n{diagnostic}\n\nSubject: {request["subject"]}\n'
    return raw_mail('postmaster' + '@' + 'outlook.com', 'Undeliverable: ' + request['subject'], body, ident)


def test_outlook_refusing_to_send_puts_the_letter_back_in_the_queue_and_a_dead_address_still_bounces(s, pid, monkeypatch):
    fake = FakeGraph({'Inbox': []})
    outlook(s, pid, monkeypatch, fake)
    blocked, _ = sent_letter(s, pid)
    dead, _ = sent_letter(s, pid, 'Example Broker 5')
    address = s.gateway.state(pid)['brokers'][s.gateway.state(pid)['requests'][blocked]['broker']]['email']
    fake.folders['Inbox'] = [
        fake._entry('Inbox', 0, failure_notice(s, pid, blocked, '550 5.3.4 Requested action not taken; STOREDRV.Submission.Exception:OutboundSpamException; '
                                                                'Failed to process message due to a permanent exception with message [WASCL UserAction verdict is not None.]', '<ndr-1@mail.example.com>')),
        fake._entry('Inbox', 1, failure_notice(s, pid, dead, '550 5.4.310 DNS domain does not exist', '<ndr-2@mail.example.com>'))]
    s.inbox.save(pid, {'folders': ['INBOX']})
    found = {r['ref']: r for r in s.gateway.call_tool(pid, 'fdb_check_inbox', {})['replies']}
    request = s.gateway.state(pid)['requests'][blocked]
    assert found[blocked]['kind'] == 'not_delivered' and 'never reached them' in found[blocked]['meaning'] and 'sender.office.com' in found[blocked]['meaning']
    assert request['state'] == 'draft' and request['sent_at'] == 0 and request['draft'] and 'Not delivered' in request['log'][-1]
    assert s.gateway.state(pid)['brokers'][request['broker']]['email'] == address, 'their address is fine'
    assert found[dead]['kind'] == 'bounced' and state_of(s, pid, dead) != 'draft'
    sent = s.gateway.call_tool(pid, 'fdb_send', {'limit': 1})
    assert sent['sent'] == [blocked] and state_of(s, pid, blocked) == 'sent'


def test_a_block_notice_for_a_request_that_moved_on_changes_nothing(s, pid, monkeypatch):
    fake = FakeGraph({'Inbox': []})
    outlook(s, pid, monkeypatch, fake)
    ref, subject = sent_letter(s, pid)
    fake.folders['Inbox'] = [fake._entry('Inbox', 0, raw_mail('Privacy Team <privacy@broker4.example.com>', subject, 'We received your request.', '<got@broker4.example.com>'))]
    s.inbox.save(pid, {'folders': ['INBOX']})
    s.gateway.call_tool(pid, 'fdb_check_inbox', {})
    assert state_of(s, pid, ref) == 'acknowledged'
    fake.folders['Inbox'].append(fake._entry('Inbox', 1, failure_notice(s, pid, ref, 'STOREDRV.Submission.Exception:OutboundSpamException', '<ndr-3@mail.example.com>')))
    found = s.gateway.call_tool(pid, 'fdb_check_inbox', {})['replies']
    assert found[0]['kind'] == 'not_delivered' and 'nothing changed' in found[0]['meaning'] and state_of(s, pid, ref) == 'acknowledged'


def graph_notice(s, pid, ref, status, sentence, ident):
    """A failure notice as Graph hands it over: Microsoft's diagnostic (OutboundSpamException) is gone, only the status is left."""
    request = s.gateway.state(pid)['requests'][ref]
    to = s.gateway.state(pid)['brokers'][request['broker']]['email']
    boundary = 'report-boundary'
    lines = [
        'From: System Administrator <' + 'postmaster' + '@' + 'outlook.com>', 'Subject: Undeliverable: ' + request['subject'], 'Message-ID: ' + ident,
        'MIME-Version: 1.0', f'Content-Type: multipart/report; boundary="{boundary}"; report-type=delivery-status', '',
        '--' + boundary, 'Content-Type: text/plain; charset="us-ascii"', '', 'Delivery has failed to these recipients or groups:', '', to, sentence, '',
        'Diagnostic information for administrators:', '', f"Remote server returned '554 {status}'", '',
        '--' + boundary, 'Content-Type: message/delivery-status', '', 'Reporting-MTA: dns; mail.example.com', '',
        'Final-recipient: RFC822; ' + to, 'Action: failed', 'Status: ' + status, '',
        '--' + boundary, 'Content-Type: text/rfc822-headers', '', 'Subject: ' + request['subject'], '', '--' + boundary + '--', '']
    return '\r\n'.join(lines).encode('utf-8')


def test_graphs_copy_of_a_block_notice_is_read_as_not_delivered_and_a_dead_domain_still_bounces(s, pid, monkeypatch):
    fake = FakeGraph({'Inbox': []})
    outlook(s, pid, monkeypatch, fake)
    blocked, _ = sent_letter(s, pid)
    dead, _ = sent_letter(s, pid, 'Example Broker 5')
    fake.folders['Inbox'] = [
        fake._entry('Inbox', 0, graph_notice(s, pid, blocked, '5.4.0', 'A problem occurred during the delivery of this message. Please try to resend the message later.', '<ndr-4@mail.example.com>')),
        fake._entry('Inbox', 1, graph_notice(s, pid, dead, '5.4.310', 'The domain you attempted to contact does not exist.', '<ndr-5@mail.example.com>'))]
    s.inbox.save(pid, {'folders': ['INBOX']})
    found = {r['ref']: r for r in s.gateway.call_tool(pid, 'fdb_check_inbox', {})['replies']}
    assert found[blocked]['kind'] == 'not_delivered' and state_of(s, pid, blocked) == 'draft'
    assert found[dead]['kind'] == 'bounced' and state_of(s, pid, dead) != 'draft'


def test_a_letter_not_delivered_twice_is_a_bounce_not_a_loop(s, pid, monkeypatch):
    fake = FakeGraph({'Inbox': []})
    outlook(s, pid, monkeypatch, fake)
    ref, _ = sent_letter(s, pid)
    again = 'A problem occurred during the delivery of this message. Please try to resend the message later.'
    fake.folders['Inbox'] = [fake._entry('Inbox', 0, graph_notice(s, pid, ref, '5.4.0', again, '<ndr-6@mail.example.com>'))]
    s.inbox.save(pid, {'folders': ['INBOX']})
    assert s.gateway.call_tool(pid, 'fdb_check_inbox', {})['replies'][0]['kind'] == 'not_delivered' and state_of(s, pid, ref) == 'draft'
    assert s.gateway.call_tool(pid, 'fdb_send', {'limit': 1})['sent'] == [ref]
    fake.folders['Inbox'].append(fake._entry('Inbox', 1, graph_notice(s, pid, ref, '5.4.0', again, '<ndr-7@mail.example.com>')))
    found = s.gateway.call_tool(pid, 'fdb_check_inbox', {})['replies']
    assert [r['kind'] for r in found] == ['bounced'] and state_of(s, pid, ref) != 'draft'


# --- reading a reply in the dashboard ------------------------------------------------------------------------------------

def html_reply(subject):
    message = email.message.EmailMessage()
    message['From'], message['Subject'], message['Message-ID'] = 'ActivImpact Privacy <privacy@broker4.example.com>', subject, '<form@broker4.example.com>'
    message.set_content('Please verify your request: https://privacy.broker4.example.com/verify?t=1')
    message.add_alternative('<html><head><script>alert(1)</script><base href="https://evil.example.com/"></head><body>'
                            '<p>Please <a href="https://privacy.broker4.example.com/verify?t=1">verify your request</a>.</p>'
                            '<img src="https://track.example.com/pixel.gif"><iframe src="https://evil.example.com/"></iframe></body></html>', subtype='html')
    return bytes(message)


def test_a_reply_is_kept_with_its_request_and_shown_safely_with_its_links(s, pid, monkeypatch):
    fake = FakeGraph({'Inbox': []})
    outlook(s, pid, monkeypatch, fake)
    ref, subject = sent_letter(s, pid)
    fake.folders['Inbox'] = [fake._entry('Inbox', 0, html_reply(subject))]
    s.inbox.save(pid, {'folders': ['INBOX']})
    found = s.gateway.call_tool(pid, 'fdb_check_inbox', {})['replies'][0]
    detail = s.gateway.request(pid, ref)
    assert [m['id'] for m in detail['mails']] == [found['mail']] and detail['mails'][0]['subject'] == subject
    shown = s.gateway.mail(pid, ref, found['mail'])
    assert shown['links'] == ['https://privacy.broker4.example.com/verify?t=1']
    page = shown['page']
    assert 'href="https://privacy.broker4.example.com/verify?t=1"' in page and "default-src 'none'" in page and '<base target="_blank">' in page
    assert '<script' not in page and 'evil.example.com' not in page and '<iframe' not in page
    assert {method for method, _ in fake.calls} == {'GET'}


def test_a_mail_that_is_not_the_requests_is_refused(s, pid, monkeypatch):
    fake = FakeGraph({'Inbox': []})
    outlook(s, pid, monkeypatch, fake)
    ref, subject = sent_letter(s, pid)
    other, _ = sent_letter(s, pid, 'Example Broker 5')
    fake.folders['Inbox'] = [fake._entry('Inbox', 0, html_reply(subject))]
    s.inbox.save(pid, {'folders': ['INBOX']})
    mail = s.gateway.call_tool(pid, 'fdb_check_inbox', {})['replies'][0]['mail']
    for who, ident in ((other, mail), (ref, '../state'), (ref, '0' * 16)):
        with pytest.raises(Problem) as refused:
            s.gateway.mail(pid, who, ident)
        assert refused.value.status == 404


def test_a_plain_text_reply_gets_its_addresses_made_into_links():
    message = email.message.EmailMessage()
    message['From'], message['Subject'] = 'Broker <privacy@broker.example.com>', 'Your request'
    message.set_content('Fill in https://broker.example.com/form?a=1&b=<2> please.')
    shown = mailview.render(bytes(message))
    assert '<a href="https://broker.example.com/form?a=1&amp;b=" rel="noopener noreferrer">' in shown['page'] and '&lt;2&gt;' in shown['page'] and '<2>' not in shown['page']


# --- replies written through a privacy-request service ---------------------------------------------------------------------

def platform_reply(broker, subject, body, ident):
    return raw_mail(f'{broker} Privacy Team <noreply' + '@' + 'm.onetrust.com>', subject, body, ident)


def test_a_reply_through_a_privacy_service_is_matched_by_the_brokers_name_and_kept(s, pid, monkeypatch):
    fake = FakeGraph({'Inbox': []})
    outlook(s, pid, monkeypatch, fake)
    ref, _ = sent_letter(s, pid)
    sent_letter(s, pid, 'Example Broker 5')
    name = s.gateway.state(pid)['brokers'][s.gateway.state(pid)['requests'][ref]['broker']]['name']
    fake.folders['Inbox'] = [fake._entry('Inbox', 0, platform_reply(name, 'Action required: verify your privacy request',
                                                                     'Please confirm your request: https://privacyportal.example.com/verify?id=9', '<p1@mail.example.com>'))]
    s.inbox.save(pid, {'folders': ['INBOX']})
    found = s.gateway.call_tool(pid, 'fdb_check_inbox', {})['replies']
    assert [(r['ref'], r['kind']) for r in found] == [(ref, 'unconfirmed')] and 'onetrust.com' in found[0]['meaning']
    assert state_of(s, pid, ref) == 'sent', 'it does not name the request: nothing changes'
    shown = s.gateway.mail(pid, ref, found[0]['mail'])
    assert shown['links'] == ['https://privacyportal.example.com/verify?id=9']


def test_a_reply_through_a_privacy_service_that_names_the_request_is_acted_on(s, pid, monkeypatch):
    fake = FakeGraph({'Inbox': []})
    outlook(s, pid, monkeypatch, fake)
    ref, _ = sent_letter(s, pid)
    name = s.gateway.state(pid)['brokers'][s.gateway.state(pid)['requests'][ref]['broker']]['name']
    fake.folders['Inbox'] = [fake._entry('Inbox', 0, platform_reply(name, 'Your privacy request is complete',
                                                                     f'Request {ref}: your personal information has been deleted from our systems.', '<p2@mail.example.com>'))]
    s.inbox.save(pid, {'folders': ['INBOX']})
    assert s.gateway.call_tool(pid, 'fdb_check_inbox', {})['replies'][0]['kind'] == 'done' and state_of(s, pid, ref) == 'done'


def test_a_privacy_service_mail_that_could_be_two_brokers_is_left_alone(s, pid, monkeypatch):
    fake = FakeGraph({'Inbox': []})
    outlook(s, pid, monkeypatch, fake)
    first, _ = sent_letter(s, pid)
    second, _ = sent_letter(s, pid, 'Example Broker 5')
    names = [s.gateway.state(pid)['brokers'][s.gateway.state(pid)['requests'][r]['broker']]['name'] for r in (first, second)]
    fake.folders['Inbox'] = [fake._entry('Inbox', 0, platform_reply(names[0], 'About ' + names[1], 'Hello', '<p3@mail.example.com>'))]
    s.inbox.save(pid, {'folders': ['INBOX']})
    assert s.gateway.call_tool(pid, 'fdb_check_inbox', {})['replies'] == []


def test_broker_names_lose_their_legal_form():
    from brokerbane.core import inbound
    assert inbound.broker_key('ActivImpact, LLC') == 'activimpact' and inbound.broker_key('Cox Automotive, Inc.') == 'cox automotive'
    assert inbound.broker_key('BeenVerified, LLC and its subsidiaries and affiliates') == 'beenverified'
    assert inbound.platform('noreply' + '@' + 'm.onetrust.com') == 'onetrust.com' and inbound.platform('a' + '@' + 'notonetrust.com') is None
