"""Reading replies: what an excuse means, what to answer, and rules people teach it."""

import contextlib
import io
import textwrap
from pathlib import Path

from brokerbane.core import cli, clock, errors, laws, records, replies, storage, templates, tracker

from .support import FdbCase


class ReplyTests(FdbCase):
    def test_replies_are_read_for_what_they_mean(self):
        cases = {
            'Your information has been deleted from our systems.': 'done',
            'We have removed your records and opted you out of future sales.': 'done',
            'We were unable to locate any records matching the information provided.': 'no_record',
            'To proceed, please send a copy of your government-issued photo ID.': 'wants_id',
            'Please submit your request through our privacy portal.': 'use_form',
            'This mailbox does not accept privacy requests by email.': 'use_form',
            'We need additional information to locate your record.': 'wants_details',
            'We are unable to process your request.': 'refused',
            'Your request has been denied.': 'refused',
            'Thank you for contacting us. We have received your request. Ticket 48213.': 'received',
            'Greetings from the support team.': 'unclear',
            # Replies that were once misread. A wrong "no record" would close a request that is still open.
            'We do not have sufficient information to verify your identity. Please provide additional information.': 'wants_details',
            'Your data will be deleted within 45 days.': 'received',
            'Your request cannot be completed at this time.': 'refused',
            'We have not deleted your data because we could not verify you.': 'refused',
            'Unfortunately your information cannot be removed.': 'refused',
            'We have no record of you in our systems.': 'no_record',
            'We do not hold any personal information about you.': 'no_record',
            'To opt out, please visit https://example.com/optout': 'use_form',
            'Please click the link below to verify your email address and confirm your request.': 'click_link',
            'Your information has been deleted. If you need additional information, contact us.': 'done',
            # Something that will happen later, or is not needed, is not what the reply says now.
            'We will be in touch once all necessary actions have been completed.': 'received',
            'We will contact you if we need any additional information.': 'received',
            'You do not need to fill in the opt-out form.': 'unclear',
            'It has not been completed yet. Our team will email you when it is done.': 'received',
            # ... and the rest of a reply still counts.
            'After review, your information has been deleted.': 'done',
            'If you want us to proceed, please send a copy of your passport.': 'wants_id',
            'Once you provide additional information, we will continue.': 'wants_details',
            'If you would like us to proceed please provide additional information so we can locate you.': 'wants_details',
            'You do not need to call us. Please submit your request through our privacy portal.': 'use_form',
        }
        for text, kind in cases.items():
            self.assertEqual(replies.classify(text), kind, text)
        self.assertEqual(set(replies.MEANING), {kind for kind, _ in replies.REPLY_RULES} | {'unclear'})

    def test_real_replies_that_were_misread(self):
        # An acknowledgement that was read as "done", which would have closed the request and stopped the reminders.
        acknowledgement = (
            'Hi, Thank you for contacting us. We\'re writing to confirm that we have received your privacy request and have '
            'begun processing it in accordance with applicable privacy regulations. Our team is now working on your request, '
            'and we will be in touch if we need any additional information from you or once all necessary actions have been '
            'completed. If you have any questions or need additional assistance, please feel free to contact us. '
            'Reference Code: 0000. Regards, Privacy Officer')
        self.assertEqual(replies.classify(acknowledgement), 'received')
        # A status update that was read as "use our form", though it says the form is not needed.
        status = (
            'Thank you for following up, and we apologize for the delay in getting back to you. Here is where your request '
            'stands. The deletion request we submitted for you on November 26 is on file with our Data Privacy team under '
            'reference #0000. It has not been completed yet, so your information can still appear on our site until it is. '
            'You do not need to submit another request or fill in the opt-out form. The request on file covers it. Our Data '
            'Privacy team will email you directly once it is completed, or if they need anything more from you to verify the '
            'request. We are closing this ticket only because your question has been answered. Your removal request itself '
            'stays open with the Data Privacy team under reference #0000.')
        self.assertEqual(replies.classify(status), 'received')
        # An address that is not read for requests, which names the right one after some explanation: read as "use our form".
        moved = (
            'Hello, Thank you for contacting us. Please note that this mailbox (privacy@broker1.example.com) is not monitored for '
            'Data Subject Requests (DSRs). To ensure your request is received and processed promptly, please submit your request '
            'through one of the following channels: Data Subject Requests (DSRs) Email: requests@broker1.example.com Web Form: Privacy Center')
        self.assertEqual(replies.classify(moved), 'moved')
        request = self.sent_request('california')
        self.assertEqual(replies.read_reply(self.state, request['ref'], moved)['kind'], 'moved')
        self.assertEqual(self.state['brokers'][request['broker']]['email'], 'requests@broker1.example.com', 'the letter goes to the address they named on their own domain')
        # An autoreply that points to the broker's portal, read as "wants more details" because it offers further details.
        portal = (
            'THIS EMAIL RESPONSE IS AN AUTOREPLY. Thank you for contacting us. THIS EMAIL INBOX IS NOT MONITORED REGULARLY. '
            'IF YOU REQUIRE ACTION, PLEASE DO THE FOLLOWING: To ensure efficient processing of any request please utilize the '
            'appropriate link provided below to access our submission portal for the type of request you would like to make. '
            'If you would like to make a data deletion request, please click here. If you require further details regarding '
            'the type of request you would like to make or for general matters, please visit our Privacy Policy.')
        self.assertEqual(replies.classify(portal), 'use_form')
        for offer in ('For more information, please see our privacy policy.', 'For further details about our practices, visit our site.'):
            self.assertNotEqual(replies.classify(offer), 'wants_details', offer)
        for demand in ('If you want us to process this request please provide your full address and date of birth.',
                       'If you require us to delete your data please provide the email address associated with your account.',
                       'For further details on your request we will need your date of birth and postal address.'):
            self.assertEqual(replies.classify(demand), 'wants_details', demand)  # no comma to stop at, and still a demand
        # Replies from a run of several hundred brokers that were read as "unclear", "done" or "refused".
        # Each is a broker's own wording, trimmed, with names taken out.
        samples = {
            'Privacy requests sent by email are not processed. To opt out of the sale or sharing of your personal information, or to ask us to delete or show you your information, please use one of these two methods.': 'use_form',
            'This email address is dedicated to customer service inquiries and is not intended for privacy-related requests. We do not accept privacy requests submitted via email.': 'use_form',
            'We do not accept data requests through email. For data deletion requests you must submit through the privacy portal.': 'use_form',
            'To complete your request, please use our self-service removal form here.': 'use_form',
            'If you wish to make a personal information request, please use our Personal Information Request Form. That form is the designated method that we use.': 'use_form',
            'If you believe we have collected personal data on you, and would like it removed, please complete a request for removal by completing this form.': 'use_form',
            'In order to help you with your data rights request, you must fill out the following form.': 'use_form',
            'Please complete this Data Subject Request Form. We cannot process your request until we have received the completed form.': 'use_form',
            'You can exercise your privacy rights under applicable law, including GDPR, using our Privacy Choices Portal.': 'use_form',
            'Result. No record was found. We hold no personal data relating to the details you provided.': 'no_record',
            'A search based on your name, email and phone number has provided no results.': 'no_record',
            'We do not hold any information associated with your name, email, phone, address or other directly-identifiable information you may have provided.': 'no_record',
            'We have processed your data request, and we were unable to find any data matching your request in our records as of this date.': 'no_record',
            'Your privacy request is complete. We did not find your information in our records. We added the contact details you provided to our suppression list.': 'no_record',
            "Thanks for reaching out! We'll review your request and follow-up if necessary.": 'received',
            'Thanks for getting in touch with us. We aim to get back to all of our customers within 24 hours.': 'received',
            'Your request has been successfully submitted. Your Request ID is shown below.': 'received',
            'If you are asking us to delete your personal data, we can confirm that we will delete all personal data associated with your email.': 'received',
        }
        # And what those wider rules must leave alone: "we could not find you" followed by a demand is still the demand, so it
        # gets its answer; thanks for a form is a receipt; a contact form in a footer is not a demand; a deletion is still done.
        samples.update({
            'We were unable to locate any records matching the information you provided. Please provide your date of birth and current address so we can search again.': 'wants_details',
            'We could not locate any records for you. To proceed, please send a copy of your government-issued ID.': 'wants_id',
            'We have processed your request. Unfortunately we could not find you; please provide your date of birth.': 'wants_details',
            'Thank you for completing our request form. Your ticket number is 12345.': 'received',
            'We have received your request and will respond within 45 days. Please do not reply to this email; for questions please use our contact form.': 'received',
            'You can use the form on our website or reply to this email, whichever you prefer. We have received your request.': 'received',
            'We have processed your request. Your data has been deleted. We could not find you on our marketing list.': 'done',
            # A portal's answer that also asks for "additional information" names its form as the way to give it (issue #55).
            'To process your request we need additional information. You must fill out the following form: Data Rights Request Form.': 'use_form',
        })
        for text, kind in samples.items():
            self.assertEqual(replies.classify(text), kind, text)

    def test_we_got_it_and_it_is_pending_is_not_a_refusal(self):
        # A refusal refuses; "not yet" and "if we cannot" do not.
        for text in (
            'Thank you for contacting us. We have received your request and it is pending processing. If we are unable to verify the request, we will contact you.',
            'Your request has not been declined. It has not been processed yet and is being worked on within the time the law allows.',
            'We received your request. Your data has not been deleted yet; deletion will be completed within 45 days.',
            'We received your request. We are unable to complete your request within 45 days and need an additional 45 days to respond.',
            'Your request is under review and we will write to you when that review ends.',
        ):
            self.assertEqual(replies.classify(text), 'received', text)
        for text in (
            'We cannot process your request.',
            'Your request is denied because we could not verify your identity.',
            'We received your request. After review, it has been declined: this law does not apply to us.',
            'We are unable to honor requests that arrive by email on behalf of someone else.',
        ):
            self.assertEqual(replies.classify(text), 'refused', text)

    def test_a_promise_is_not_a_deletion_and_an_out_of_office_note_is_not_a_refusal(self):
        cases = {
            # Nothing is gone yet: the request stays open and is chased like any other.
            'Your request has been processed and your information will be removed from our systems within 30 days.': 'received',
            'We have processed your request. If present in our database, your record will be suppressed in the next update.': 'received',
            # It is gone, and the rest is about backups.
            'Your request has been processed. Your data has been deleted and will be removed from our backups within 90 days.': 'done',
            # Said plainly, in the past.
            'We deleted your personal information from our systems on 3 December.': 'done',
            'Your record was removed from our database and suppressed from future files.': 'done',
            'Your information has now been removed.': 'done',
            'Your record was not removed.': 'unclear',
            'We will write to you once your record was removed.': 'unclear',
            # The sender is away; that says nothing about the request.
            'Auto-Reply: your message\nThank you for your email. We are unable to process requests sent to this mailbox during the holiday closure.': 'received',
            'Automatic reply: Privacy request\nI am out of the office and cannot process email until Monday.': 'received',
            'We are unable to process requests of this kind.': 'refused',
            # Nothing held, a mailbox that takes no requests, a link with a clock on it, a law for somebody else.
            'Your email address was not found in our system.': 'no_record',
            'We searched our records using the details you gave and nothing matched.': 'no_record',
            'This mailbox does not process privacy requests. Requests are accepted only through our request page or by phone.': 'use_form',
            'To finish your request, confirm it within 24 hours using the button below, or it will be cancelled.': 'click_link',
            # Rights for Californians only: someone living elsewhere has nothing there; a person in the US gets it read as a refusal.
            'These rights apply only to residents of California. Because you live elsewhere, we will not be taking action on your request.': 'out_of_region',
        }
        for text, kind in cases.items():
            self.assertEqual(replies.classify(text), kind, text)
        self.assertIn('expire', replies.MEANING['click_link'])

    def test_a_reply_it_cannot_read_is_taught_once_and_read_from_then_on(self):
        request = self.sent_request('california')
        odd = 'Your file is now in the purge queue with our vendor.'
        first = replies.read_reply(self.state, request['ref'], odd)
        self.assertEqual(first['kind'], 'unclear')
        self.assertIn('teach', first['meaning'])
        # What it is taught must be a meaning it knows and plain words that say nothing about the person.
        for kind, phrase in [('nonsense', 'purge queue'), ('unclear', 'purge queue'), ('received', 'queue'),
                             ('received', 'ticket 4471 purge queue'), ('received', 'write to sample@example.com please'), ('received', 'see example.com/optout page')]:
            with self.assertRaises(errors.Oops, msg=phrase):
                replies.teach(self.state, kind, phrase)
        # Each refusal says what was wrong, so a phrase that is only too long is not mistaken for one that names someone.
        with self.assertRaisesRegex(errors.Oops, 'that was 14'):
            replies.teach(self.state, 'received', 'please allow sufficient time for our team to verify your identity and process it')
        with self.assertRaisesRegex(errors.Oops, 'numbers, addresses and links'):
            replies.teach(self.state, 'received', 'ticket 4471 purge queue')
        self.assertEqual(replies.teach(self.state, 'received', '  In the PURGE queue ')['share'], ['received: in the purge queue'])
        self.assertEqual(replies.read_reply(self.state, request['ref'], odd)['kind'], 'received')
        # Teaching the same words again changes the rule; it does not pile up.
        replies.teach(self.state, 'done', 'in the purge queue')
        self.assertEqual(replies.share(self.state), ['done: in the purge queue'])
        # What a person teaches is checked before the built-in rules.
        self.assertEqual(replies.classify('We have received your request.', [['refused', 'received your request']]), 'refused')
        self.assertEqual(replies.classify(odd), 'unclear')
        self.assertTrue(all(len(rule) == 2 and rule[0] in replies.MEANING for rule in replies.LEARNED))

    def test_a_bounce_a_moved_address_and_a_broker_that_said_done_long_ago(self):
        request = self.sent_request('california')
        ref, broker = request['ref'], self.state['brokers'][request['broker']]
        domain = broker['email'].split('@')[1]
        # An address somewhere else is never believed, whatever the reply says.
        elsewhere = replies.read_reply(self.state, ref, 'This mailbox is no longer monitored. Please write to privacy@somewhere-else.example instead.')
        self.assertEqual((elsewhere['kind'], request['state'], broker['email'].split('@')[1]), ('moved', 'sent', domain))
        # An address on the broker's own domain is, and the same letter is ready to go there.
        moved = replies.read_reply(self.state, ref, 'Please send your request to dsar@' + domain + ' instead. Thank you.')
        self.assertEqual((moved['kind'], request['state'], broker['email']), ('moved', 'draft', 'dsar@' + domain))
        self.assertIn(ref, [item['ref'] for item in records.unsent(self.state)])
        tracker.mark_sent(self.state, [ref])
        # A bounce is not silence to be chased: the request stops at "their address is dead", or moves to their form.
        bounce = 'Delivery Status Notification (Failure). Address not found. Your message was not delivered. Subject: ' + request['subject']
        self.assertEqual(replies.classify(bounce), 'bounced')
        self.assertEqual(replies.read_reply(self.state, '', bounce)['kind'], 'bounced')
        self.assertIn(request['state'], ('bounced', 'form'))
        self.assertEqual(tracker.chase(self.state)['reminders'], [])
        tracker.status(self.state)
        # A broker that said "done" is left alone for AGAIN_DAYS, then asked again with a new letter.
        request['state'] = 'done'
        self.assertNotIn(request['broker'], [r['broker'] for r in tracker.prepare(self.state, 999)])
        request['sent_at'] = clock.now() - (tracker.AGAIN_DAYS + 1) * clock.DAY
        again = [r for r in tracker.prepare(self.state, 999) if r['broker'] == request['broker']]
        self.assertEqual(len(again), 1)
        self.assertNotEqual(again[0]['ref'], ref)
        self.assertEqual(tracker.prepare(self.state, 999), [])
        for text, kind in {'Your information has been deleted. Questions? Write to privacy@example.com instead of replying.': 'done',
                           'This mailbox is not monitored. Please use our web form.': 'use_form',
                           'We have received your request and will respond within 45 days.': 'received'}.items():
            self.assertEqual(replies.classify(text), kind, text)

    def test_a_reply_finds_its_own_request_and_an_empty_paste_is_refused(self):
        request = self.sent_request()
        other = tracker.prepare(self.state, 1)[0]
        tracker.mark_sent(self.state, [other['ref']])
        text = 'Subject: RE: ' + request['subject'].upper() + '\n\nYour information has been deleted.'
        result = replies.read_reply(self.state, '', text)
        self.assertEqual((result['ref'], result['kind']), (request['ref'], 'done'))
        self.assertEqual(other['state'], 'sent', 'the other request is untouched')
        with self.assertRaises(errors.Oops) as caught:
            replies.read_reply(self.state, '', 'Your information has been deleted.')
        self.assertIn('which request', str(caught.exception))
        with self.assertRaises(errors.Oops):
            replies.read_reply(self.state, other['ref'], '   \n')
        reply = Path(self.folder.name, 'reply.txt')
        reply.write_text('About ' + other['ref'] + ': we found no records matching your details.', encoding='utf-8')
        storage.save(self.state)
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(cli.main(['reply', str(reply)]), 0, 'a file alone is enough')
        self.assertEqual(storage.load()['requests'][other['ref']]['state'], 'no_record')

    def test_our_own_letters_quoted_back_are_not_read_as_the_broker_speaking(self):
        for place in laws.PLACES:  # every law's letter, each broker a new request
            request = self.sent_request(place)
            profile, broker = self.state['profile'], self.state['brokers'][request['broker']]
            law = request['law']
            ours = {'request': request['body'], 'reminder': templates.reminder_letter(profile, broker, law, request)[1], 'id refusal': templates.ID_WALL}
            ours.update(('answer to ' + kind, templates.answer_letter(profile, broker, law, request, kind)[1]) for kind in templates.ANSWERS)
            if laws.REGULATOR[law][0]:
                ours['final notice'] = templates.final_notice(profile, broker, law, request)[1]
            for name, letter in ours.items():
                quotes = {
                    'marked': 'On Mon, 30 Nov 2026 at 09:00, ' + profile['name'] + ' <' + profile['email'] + '> wrote:\n'
                              + '\n'.join('> ' + line for paragraph in letter.split('\n') for line in textwrap.wrap(paragraph, 60) or ['']),
                    'flattened': 'On Mon, 30 Nov 9:00 AM , ' + profile['name'] + ' <' + profile['email'] + '> wrote: ' + ' '.join(letter.split()),
                }
                for style, quote in quotes.items():
                    for theirs, kind in [('Thank you for your request. We are still working on it.', 'received'),
                                         ('Your information has been deleted from our systems.', 'done'),
                                         ('To proceed, please send a copy of your passport.', 'wants_id')]:
                        reply = theirs + '\n\n' + quote
                        self.assertEqual(replies.classify(replies.without_our_words(reply, replies.our_letters(self.state, request))), kind, place + ', ' + name + ' quoted ' + style + ': ' + theirs)
                    self.assertEqual(replies.classify(replies.without_our_words(quote, replies.our_letters(self.state, request))), 'unclear', 'our letter alone says nothing about the broker')
                    below = quote + '\n\nWe were unable to locate any records matching the information provided.'
                    self.assertEqual(replies.classify(replies.without_our_words(below, replies.our_letters(self.state, request))), 'no_record', 'an answer under the quote is read too')
        # A real ticket closure that quoted the whole letter after "wrote:" was read as a refusal, because the letter
        # asks for "the specific reason any part of this request is declined". The reference in the quote still finds it.
        request = self.sent_request('us_other')
        closing = ('Dear Requestor, Thank you for submitting a deletion request. We have submitted your information into the '
                   'platform our organization uses to process data deletion requests. Once the deletion request is complete, you '
                   'will receive an automated notification. We are closing this ticket at this time but if you have any additional '
                   'questions or concerns, please do not hesitate to contact us. Kind regards, Privacy Team\n'
                   'On Thu, 26 Nov 3:41 PM , Avery <avery@example.com> wrote: ' + ' '.join(request['body'].split()))
        self.assertEqual(replies.classify(closing), 'refused', 'read whole, the quote is what decides')
        result = replies.read_reply(self.state, '', 'Subject: Re: Request Updated - ' + request['subject'] + '\n\n' + closing)
        self.assertEqual((result['ref'], result['kind'], result['answer']), (request['ref'], 'received', None))
        self.assertEqual(request['state'], 'acknowledged')

    def test_a_link_to_click_is_explained_and_never_followed_or_answered(self):
        request = self.sent_request()
        result = replies.read_reply(self.state, request['ref'], 'Please click the link below to verify your email address.')
        self.assertEqual(result['kind'], 'click_link')
        self.assertIsNone(result['answer'])
        self.assertIn('never clicks links', result['meaning'])
        self.assertEqual(self.state['requests'][request['ref']]['state'], 'sent', 'the request stays open')
