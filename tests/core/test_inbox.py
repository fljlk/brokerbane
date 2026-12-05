"""Reading replies from the person's own mailbox, through a stand-in IMAP server."""

import imaplib
import json
import os
import re
from unittest import mock

from brokerbane.core import clock, errors, inbound, person, tracker

from .support import FdbCase


def imap_heads(box, numbers, arrived=None, blank=b''):
    """What a mail server answers to a fetch of INTERNALDATE and a few header lines for a set of messages."""
    items = [b'9 (FLAGS (\\Seen))']  # servers may slip another message's flag change in first (issue #21)
    for number in numbers.split(b','):
        head = re.split(rb'\r?\n\r?\n', box[number] or blank, maxsplit=1)[0] + b'\r\n\r\n'
        stamp = imaplib.Time2Internaldate((arrived or {}).get(number, clock.now())).encode()
        items += [(number + b' (INTERNALDATE ' + stamp + b' BODY[HEADER.FIELDS (FROM SUBJECT MESSAGE-ID)] {' + str(len(head)).encode() + b'}', head), b')']
    return 'OK', items


class InboxTests(FdbCase):
    def raw_mail(self, sender, subject, body, ident=None, markup=False, headers=None):
        from email.message import EmailMessage
        message = EmailMessage()
        if sender is not None:
            message['From'] = sender
        if subject is not None:
            message['Subject'] = subject
        if ident is not None:
            message['Message-ID'] = ident
        for name, value in (headers or {}).items():
            message[name] = value
        message.set_content(body, subtype='html' if markup else 'plain')
        return bytes(message)

    def imap_server(self, boxes, calls=None):
        """A stand-in for the IMAP mailbox: `boxes` maps `ref` -> {msg_num: raw_bytes_or_None}."""
        calls = [] if calls is None else calls
        flat = {number: raw for per_ref in boxes.values() for number, raw in per_ref.items()}
        # A message whose body never comes back still has headers: its subject names the request it is filed under.
        heads = {number: raw or ('Subject: Re: ' + ref).encode() for ref, per_ref in boxes.items() for number, raw in per_ref.items()}

        class Mailbox:
            def __init__(self, host, ssl_context=None):
                calls.append(('connect', host, ssl_context is not None))

            def __enter__(self):
                return self

            def __exit__(self, *problem):
                return False

            def login(self, user, password):
                calls.append(('login', user, password))
                if password != 'app-password-for-test':
                    raise imaplib.IMAP4.error('AUTHENTICATIONFAILED')

            def select(self, folder, readonly=False):
                calls.append(('select', folder, readonly))

            def search(self, charset, *criteria):
                calls.append(('search',) + criteria)
                return 'OK', [b' '.join(sorted(flat))]

            def fetch(self, number, what):
                calls.append(('fetch', what))
                if what.startswith('(INTERNALDATE'):
                    return imap_heads(heads, number)
                raw = flat.get(number)
                # Servers may slip another message's flag change in first, or send no body at all (issue #21).
                return 'OK', [b'9 (FLAGS (\\Seen))', (b'x', raw), b')'] if raw else [number + b' (BODY[] NIL)']

        return Mailbox, calls

    def test_replies_are_read_from_the_persons_own_mailbox_without_changing_it(self):
        request = self.sent_request('california')
        ref, broker = request['ref'], self.state['brokers'][request['broker']]
        draft = tracker.prepare(self.state, 1)[0]
        domain = broker['email'].split('@')[1]
        box = {b'1': self.raw_mail('Privacy Team <noreply@' + domain + '>', 'Re: ' + request['subject'], '<p>Your information <b>has&nbsp;been deleted</b>. We&#39;re done.</p>', '<one@example.com>', True),
               b'2': self.raw_mail('helper@somewhere-else.example', 'Re: ' + request['subject'], 'Please send a copy of your passport.', '<two@example.com>'),
               b'3': self.raw_mail(self.state['profile']['email'], request['subject'], 'my own letter', '<three@example.com>'),
               b'4': None}  # a match whose body never comes back
        Mailbox, calls = self.imap_server({ref: box})

        with self.assertRaises(errors.Oops, msg='a provider it does not know is said so, not guessed'):
            inbound.inbox(self.state, 'app-password-for-test', Mailbox)
        self.assertEqual(calls, [])
        os.environ['FDB_IMAP_HOST'] = 'imap.example.com'
        with self.assertRaises(errors.Oops):
            inbound.inbox(self.state, 'wrong', Mailbox)
        found = inbound.inbox(self.state, 'app-password-for-test', Mailbox)
        self.assertEqual([item['kind'] for item in found], ['done', 'stranger'])
        self.assertEqual(request['state'], 'done', 'the reply from the broker\'s own domain was acted on; the stranger\'s was not')
        self.assertIn('somewhere-else.example', found[1]['meaning'])
        # It only looks: the folder is opened read-only, messages are peeked at, and only its own references are searched for.
        self.assertIn(('select', 'INBOX', True), calls)
        self.assertEqual({call[1] for call in calls if call[0] == 'fetch'}, {'(INTERNALDATE BODY.PEEK[HEADER.FIELDS (FROM SUBJECT MESSAGE-ID)])', '(BODY.PEEK[])'})
        since = inbound.imap_day(request['sent_at'])
        self.assertEqual([call[1:] for call in calls if call[0] == 'search'], [('SINCE', since)], 'one search a look, for mail since the first letter; the matching is done here')
        self.assertNotIn(b'my own letter', b''.join(str(call).encode() for call in calls))
        self.assertEqual(sum(1 for call in calls if call == ('fetch', '(BODY.PEEK[])')), 3, 'only the matches are downloaded, and not your own letter')
        self.assertTrue(all(call[2] for call in calls if call[0] == 'connect'))
        self.assertNotIn(draft['ref'], str(calls))
        # A second look reads nothing twice.
        self.assertEqual(inbound.inbox(self.state, 'app-password-for-test', Mailbox), [])
        self.assertNotIn('app-password-for-test', json.dumps(self.state))

    def test_a_bounce_and_a_reply_that_drops_the_reference_are_still_read(self):
        from email.message import EmailMessage
        person.set_profile(self.state, 'Avery Exampleton', 'avery@example.com', 'Sampleville', 'CA', 'USA', 'california')  # only the brokers below
        for n in (1, 2, 3):
            self.state['brokers']['b-' + str(n)] = {'name': 'Broker ' + str(n), 'email': 'privacy@broker' + str(n) + '.example.com', 'website': 'https://broker' + str(n) + '.example.com'}
        self.state['brokers']['b-4'] = {'name': 'Broker 1 Again', 'email': 'other@broker1.example.com', 'website': 'https://broker1.example.com'}  # once privacy@broker4, corrected
        self.state['brokers']['b-5'] = {'name': 'Free Mail Broker', 'email': 'brokerfive@freemail.example.com', 'website': ''}
        made = {r['broker']: r for r in tracker.prepare(self.state, 10)}
        tracker.mark_sent(self.state, [r['ref'] for r in made.values()])
        dead, quiet = made['b-2'], made['b-3']
        self.state['brokers']['b-2']['website'] = ''  # no form to fall back on, so the bounce closes the request

        bounce = EmailMessage()
        bounce['From'], bounce['Subject'], bounce['Message-ID'] = 'Mail Delivery Subsystem <mailer-daemon@mail.example.com>', 'Delivery Status Notification (Failure)', '<bounce@example.com>'
        bounce.set_content("Address not found. Your message wasn't delivered to privacy@broker2.example.com because the address couldn't be found.")
        bounce.add_attachment('From: x\nSubject: ' + dead['subject'] + '\n', subtype='rfc822-headers')
        reply = EmailMessage()
        reply['From'], reply['Subject'], reply['Message-ID'] = 'privacy@broker3.example.com', 'Identity Verification Required', '<reply@example.com>'
        reply.set_content("Please respond to this email with a copy of your driver's license or passport.\n\n> Subject: " + quiet['subject'])
        # Mail from the broker's domain that does not name the request may be about something else entirely.
        receipt = EmailMessage()
        receipt['From'], receipt['Subject'], receipt['Message-ID'] = 'orders@broker3.example.com', 'Your order', '<receipt@example.com>'
        receipt.set_content('Your payment has been processed. Thank you for shopping with us.')
        # A server still trying says so in its delivery report; it has not given up.
        delay = ('From: Mail Delivery Subsystem <mailer-daemon@mail.example.com>\nSubject: Delivery Status Notification (Delay)\nMessage-ID: <delay@example.com>\n'
                 'MIME-Version: 1.0\nContent-Type: multipart/report; report-type=delivery-status; boundary="b"\n\n'
                 '--b\nContent-Type: text/plain\n\nDelivery incomplete. There was a temporary problem delivering your message to privacy@broker3.example.com. Gmail will retry for 46 more hours.\n'
                 '--b\nContent-Type: message/delivery-status\n\nReporting-MTA: dns; mail.example.com\n\nFinal-Recipient: rfc822; privacy@broker3.example.com\nAction: delayed\nStatus: 4.4.1\n'
                 '--b\nContent-Type: text/rfc822-headers\n\nTo: privacy@broker3.example.com\nSubject: ' + quiet['subject'] + '\n--b--\n').encode()
        # Outlook's bounce carries the letter's subject, so the reference search finds it; it still must name the address in use now.
        outlook = EmailMessage()
        outlook['From'], outlook['Subject'], outlook['Message-ID'] = 'postmaster@outlook.example.com', 'Undeliverable: ' + made['b-4']['subject'], '<outlook@example.com>'
        outlook.set_content("Your message to privacy@broker4.example.com couldn't be delivered.")
        # A bounce from before the letter was sent again to a corrected address names the old address. It is not a bounce of this letter.
        old = EmailMessage()
        old['From'], old['Subject'], old['Message-ID'] = 'Mail Delivery Subsystem <mailer-daemon@mail.example.com>', 'Delivery Status Notification (Failure)', '<old-bounce@example.com>'
        old.set_content("Address not found. Your message wasn't delivered to privacy@broker4.example.com because the domain couldn't be found.")
        old.add_attachment('From: x\nTo: privacy@broker4.example.com\nSubject: ' + made['b-4']['subject'] + '\n', subtype='rfc822-headers')
        # Mail from a domain two open requests share, from a free mail domain, or from before the letter, names nobody.
        shared_domain, free, early = EmailMessage(), EmailMessage(), EmailMessage()
        for message, sender, ident in ((shared_domain, 'news@broker1.example.com', '<shared@example.com>'), (free, 'brokerfive@freemail.example.com', '<free@example.com>'),
                                       (early, 'privacy@broker3.example.com', '<early@example.com>')):
            message['From'], message['Subject'], message['Message-ID'] = sender, 'Your data has been deleted', ident
            message.set_content('Your data has been deleted.')
        box = {b'5': bytes(outlook), b'6': bytes(old), b'7': bytes(bounce), b'8': bytes(reply), b'9': bytes(receipt), b'10': delay,
               b'11': bytes(shared_domain), b'12': bytes(free), b'13': bytes(early)}
        arrived = {b'13': dead['sent_at'] - 3 * clock.DAY}  # a server's search by day can still return it
        searched, fetched = [], []

        class Mailbox:
            def __init__(self, host, ssl_context=None):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *problem):
                return False

            def login(self, user, password):
                pass

            def select(self, folder, readonly=False):
                assert readonly

            def search(self, charset, *criteria):
                searched.append(criteria)
                return 'OK', [b' '.join(sorted(box, key=int)) if criteria == ('SINCE', inbound.imap_day(dead['sent_at'])) else b'']

            def fetch(self, number, what):
                fetched.append(number)
                return imap_heads(box, number, arrived) if what.startswith('(INTERNALDATE') else ('OK', [(b'x', box[number]), b')'])

        os.environ['FDB_IMAP_HOST'] = 'imap.example.com'
        self.addCleanup(os.environ.pop, 'FDB_IMAP_HOST', None)
        shared = mock.patch.object(inbound, 'SHARED_MAIL', inbound.SHARED_MAIL | {'freemail.example.com'})
        shared.start()
        self.addCleanup(shared.stop)
        found = inbound.inbox(self.state, 'app-password-for-test', Mailbox)
        self.assertEqual([(item['ref'], item['kind']) for item in found], [(dead['ref'], 'bounced'), (quiet['ref'], 'wants_id'), (quiet['ref'], 'unconfirmed'), (quiet['ref'], 'delayed')])
        self.assertEqual(dead['state'], 'bounced', 'the bounce is matched by the copy of the letter it carries')
        self.assertIn('I do not agree to send one', found[1]['answer']['body'], 'the reply that names the request only in its quote is answered like any other')
        self.assertEqual((found[2]['reads_as'], found[2]['answer']), ('done', None))
        self.assertNotIn(quiet['state'], ('done', 'bounced'), 'neither the delay nor the receipt closed the request')
        self.assertFalse({b'11', b'12', b'13'} & set(fetched[1:]), 'a shared domain, a free mail domain and mail from before the letter are not downloaded')
        self.assertEqual(len(searched), 1)
        before = len(fetched)
        self.assertEqual(inbound.inbox(self.state, 'app-password-for-test', Mailbox), [], 'nothing is read twice')
        self.assertEqual(len(fetched) - before, 1, 'nor downloaded twice, not even a bounce of an old address: only the header list is asked for again')
        self.assertNotIn(made['b-4']['state'], ('bounced', 'form'), 'the old bounce left the corrected letter alone')
        self.assertEqual(inbound.imap_day(clock.DAY), '01-Jan-1970', 'a server dates mail in its own timezone, so the search starts a day early')

    def test_inbox_reads_multiple_headerless_messages_without_blocking_or_repeating(self):
        request = self.sent_request('california')
        ref, broker = request['ref'], self.state['brokers'][request['broker']]
        domain = broker['email'].split('@')[1]
        box = {
            b'1': self.raw_mail('privacy@' + domain, 'Re: ' + request['subject'], 'We have received your request. Ticket 101.', None, headers={'Date': 'Mon, 30 Nov 2026 10:00:00 +0000', 'X-Server-Tag': 'fetch-1'}),
            b'2': self.raw_mail('privacy@' + domain, 'Re: ' + request['subject'], 'Your information has been deleted.', '   ', headers={'Date': 'Mon, 30 Nov 2026 10:05:00 +0000'}),
        }
        Mailbox, _ = self.imap_server({ref: box})
        os.environ['FDB_IMAP_HOST'] = 'imap.example.com'
        found = inbound.inbox(self.state, 'app-password-for-test', Mailbox)
        self.assertEqual([item['kind'] for item in found], ['received', 'done'])
        self.assertEqual(request['state'], 'done')
        self.assertNotIn('None', self.state['read'])
        self.assertEqual(len(self.state['read']), 2)
        self.assertTrue(all(ident.startswith('sha256:') for ident in self.state['read']))
        box[b'1'] = self.raw_mail('privacy@' + domain, 'Re: ' + request['subject'], 'We have received your request. Ticket 101.', None, headers={'Date': 'Mon, 30 Nov 2026 10:00:00 +0000', 'X-Server-Tag': 'fetch-2'})
        self.assertEqual(inbound.inbox(self.state, 'app-password-for-test', Mailbox), [])

    def test_inbox_never_matches_empty_domains(self):
        self.person('california')
        self.state['brokers']['form-only'] = {'name': 'Form Only Broker Inc', 'email': '', 'website': 'https://formonly.example.com'}
        sheet = tracker.prepare_forms(self.state, 1)[0]
        tracker.mark_sent(self.state, [sheet['ref']])
        emailed = tracker.prepare(self.state, 1)[0]
        tracker.mark_sent(self.state, [emailed['ref']])
        Mailbox, _ = self.imap_server({
            sheet['ref']: {
                b'1': self.raw_mail(None, 'Re: ' + sheet['subject'], 'Your information has been deleted.', '<no-from-form@example.com>'),
                b'2': self.raw_mail('someone@other.example.com', 'Re: ' + sheet['subject'], 'Your information has been deleted.', '<stranger-form@example.com>'),
            },
            emailed['ref']: {
                b'3': self.raw_mail(None, 'Re: ' + emailed['subject'], 'Your information has been deleted.', '<no-from-mail@example.com>'),
            },
        })
        os.environ['FDB_IMAP_HOST'] = 'imap.example.com'
        found = inbound.inbox(self.state, 'app-password-for-test', Mailbox)
        self.assertEqual([item['kind'] for item in found], ['stranger', 'stranger', 'stranger'])
        self.assertEqual((sheet['state'], emailed['state']), ('sent', 'sent'))
        self.assertIn('an unknown address', found[0]['meaning'])
