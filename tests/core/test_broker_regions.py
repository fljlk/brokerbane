"""Where brokers hold people, and only writing to the ones that can hold you."""

import contextlib
import io
import json
from pathlib import Path

from brokerbane.core import clock, commands, person, regions, registry, replies, roster, tracker

from .support import FdbCase

US = ['california', 'us_other']
LIST = {
    'ca-1': {'name': 'Plain Registry Data LLC', 'email': 'privacy@plain.example.com', 'website': 'https://www.plain.example.com', 'rights_url': '', 'source': 'california registry'},
    'tx-2': {'name': 'Europa Daten GmbH', 'email': 'privacy@europa.example.com', 'website': 'https://www.europa-daten.example.de', 'rights_url': '', 'source': 'texas registry'},
    'more-local': {'name': 'Annuaire Exemple SAS', 'email': 'dpo@annuaire.example.com', 'website': 'https://annuaire.example.com', 'rights_url': '', 'source': 'reported, with evidence', 'only': ['eu']},
    'app-shop': {'name': 'Example Shop Platform', 'email': 'privacy@shop.example.com', 'website': 'https://shop.example.com', 'rights_url': '', 'source': 'platform, read on its own pages'},
}


class DerivingTests(FdbCase):
    def test_each_kind_of_entry_gets_its_regions_and_says_where_they_come_from(self):
        cases = {
            'ca-1': (US, 'registry'),
            'tx-2': (['california', 'eu', 'us_other'], 'domain'),
            'more-local': (['eu'], 'evidence'),
            'app-shop': (['global'], 'listed'),
        }
        for key, expected in cases.items():
            self.assertEqual(regions.derive(key, LIST[key]), expected, key)
        self.assertEqual(regions.derive('me-1234abcd', {'name': 'Added By Hand'}), (['global'], 'listed'))
        self.assertEqual(regions.derive('imp-community-acme', {'name': 'Acme'}), (['global'], 'unknown'))

    def test_only_real_country_domains_count(self):
        for site, places in (('https://data.example.io', US), ('https://data.example.ai', US), ('https://data.example.co', US),
                             ('https://data.example.com.co', ['california', 'colombia', 'us_other']), ('www.data.example.co.uk/privacy', ['california', 'uk', 'us_other']),
                             ('https://data.example.fr; https://data.example.com', ['california', 'eu', 'us_other']), ('', US)):
            self.assertEqual(regions.derive('ca-9', {'name': 'X', 'website': site})[0], places, site)
        self.assertEqual(regions.derive('ca-9', {'name': 'X', 'website': '', 'email': 'privacy' + '@' + 'example.ch'})[0], ['california', 'switzerland', 'us_other'], 'a privacy address counts too')

    def test_a_reviewed_correction_needs_evidence_and_then_decides(self):
        fix = {'ca-1': {'regions': ['global'], 'evidence': 'https://www.plain.example.com/privacy', 'checked': '2026-12-06'}}
        self.assertEqual(regions.derive('ca-1', LIST['ca-1'], fix), (['global'], 'reviewed'))
        self.assertEqual(regions.derive('ca-1', LIST['ca-1'], {'ca-1': {'regions': ['global']}}), (US, 'registry'), 'no evidence, no correction')
        self.assertEqual(regions.derive('ca-1', LIST['ca-1'], {'ca-1': {'regions': ['atlantis'], 'evidence': 'https://x.example.com'}}), (US, 'registry'))

    def test_the_list_stores_regions_and_one_company_holds_the_regions_of_every_copy(self):
        registry.MORE_LIST = Path(self.folder.name, 'more.json')
        registry.MORE_LIST.write_text(json.dumps({'regions': {'ca-1': {'name': 'Plain Registry Data LLC', 'regions': ['uk'], 'evidence': 'https://www.plain.example.com/uk', 'checked': '2026-12-06'}}}), encoding='utf-8')
        listed = {**LIST, 'or-data-7': {'name': 'Europa Daten', 'email': 'privacy@europa.example.com', 'website': '', 'same_as': 'more-local'}}
        found = registry.usable(listed)
        self.assertEqual((found['ca-1']['regions'], found['ca-1']['regions_from']), (['uk'], 'reviewed'))
        self.assertEqual((found['more-local']['regions'], found['more-local']['regions_from']), (['california', 'eu', 'us_other'], 'evidence'))
        self.assertNotIn('or-data-7', found)
        self.assertEqual(regions.of('ca-1', found['ca-1']), (['uk'], 'reviewed'), 'what the list stored is used as it is')

    def test_labels(self):
        self.assertEqual(regions.label(['global']), 'Everywhere')
        self.assertEqual(regions.label(US), 'US')
        self.assertEqual(regions.label(['california', 'eu', 'us_other']), 'US, EU')
        self.assertEqual(regions.label(['quebec', 'canada_other']), 'Canada')
        self.assertEqual(regions.label(['california']), 'California')


class RelevanceTests(FdbCase):
    def living_in(self, place):
        person.set_profile(self.state, 'Avery Exampleton', 'avery@example.com', 'Lyon', '', 'France', place)
        roster.take(self.state, registry.usable({key: dict(broker) for key, broker in LIST.items()}))

    def test_a_person_in_france_is_written_to_only_by_brokers_that_can_hold_them(self):
        self.living_in('eu')
        self.assertEqual([k for k in LIST if regions.relevant(self.state, k)], ['tx-2', 'more-local', 'app-shop'])
        written = {r['broker'] for r in tracker.prepare(self.state, 99)}
        self.assertEqual(written, {'tx-2', 'more-local'}, 'a platform still needs naming; a US-only broker gets nothing')
        self.assertEqual(regions.outside(self.state), 1)

    def test_a_person_in_california_is_not_made_to_write_to_an_eu_only_broker(self):
        self.living_in('california')
        self.assertEqual({r['broker'] for r in tracker.prepare(self.state, 99)}, {'ca-1', 'tx-2'})

    def test_a_person_anywhere_else_gets_brokers_that_hold_everyone(self):
        self.living_in('other')
        self.assertEqual([k for k in LIST if regions.relevant(self.state, k)], ['app-shop'])
        self.assertEqual(tracker.prepare(self.state, 99), [])

    def test_including_and_every_region(self):
        self.living_in('eu')
        regions.choose(self.state, 'ca-1', include=True)
        self.assertTrue(regions.relevant(self.state, 'ca-1'))
        self.assertIn('ca-1', {r['broker'] for r in tracker.prepare(self.state, 99)})
        result = regions.choose(self.state, 'ca-1', include=False)
        self.assertEqual(result['set_aside'], 1, 'setting it back sets its unsent letter aside')
        self.assertFalse(any(r['broker'] == 'ca-1' for r in self.state['requests'].values()))
        regions.choose(self.state, every=True)
        self.assertTrue(regions.relevant(self.state, 'ca-1'))
        regions.mark_out(self.state, 'ca-1', 'req-00000000')
        self.assertFalse(regions.relevant(self.state, 'ca-1'), 'a broker that said it holds only people elsewhere stays out, even with every region on')
        regions.choose(self.state, 'ca-1', include=True)
        self.assertTrue(regions.relevant(self.state, 'ca-1'))
        self.assertIsNone(regions.marked_out(self.state, 'ca-1'), 'including it clears the mark')

    def test_unsent_letters_from_before_are_set_aside_and_sent_ones_are_kept_but_not_chased(self):
        self.living_in('us_other')
        made = {r['broker']: r for r in tracker.prepare(self.state, 99)}
        tracker.mark_sent(self.state, [made['tx-2']['ref']])
        person.set_profile(self.state, 'Avery Exampleton', 'avery@example.com', 'Lyon', '', 'France', 'eu')  # moved, letters to ca-1 still unsent
        self.assertEqual(regions.sweep(self.state), 1)
        self.assertNotIn(made['ca-1']['ref'], self.state['requests'])
        # A sent letter to a broker outside the region is kept for its replies, and not chased.
        regions.choose(self.state, 'ca-1', include=True)
        sent = tracker.prepare(self.state, 99, 'Plain')[0]
        tracker.mark_sent(self.state, [sent['ref']])
        regions.choose(self.state, 'ca-1', include=False)
        sent['due_at'] = 1
        self.assertEqual(tracker.chase(self.state)['reminders'], [], 'no reminder to a broker that cannot hold you')
        self.assertIn(sent['ref'], self.state['requests'])
        regions.choose(self.state, 'ca-1', include=True)
        self.assertEqual([r['ref'] for r in tracker.chase(self.state)['reminders']], [sent['ref']], 'included, it is chased again')

    def test_the_search_says_where_a_broker_holds_people(self):
        self.living_in('eu')
        found = {b['name']: b for b in roster.find_brokers(self.state)['brokers']}
        self.assertEqual(found['Plain Registry Data LLC']['holds_people_in'], 'US')
        self.assertEqual(found['Plain Registry Data LLC']['status'], 'outside where you live, not written to')
        self.assertEqual(found['Annuaire Exemple SAS']['status'], 'not asked yet')

    def test_the_command_line_shows_and_changes_the_choices(self):
        self.living_in('eu')
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            commands.do_regions(self.state, 'include', 'plain')
            commands.do_regions(self.state)
        self.assertIn('Included 1 brokers.', output.getvalue())
        self.assertIn('Included by you: Plain Registry Data LLC', output.getvalue())
        self.assertIn('outside your region, not written to or chased: 0', output.getvalue())


class OutOfRegionReplyTests(FdbCase):
    WORDINGS = [
        'Thank you for your request. We only maintain information about U.S. residents, so we have no data about you.',
        'The CCPA applies to California residents only. As you are not a California resident, we cannot process your request.',
        'Our services are only available to residents of the United States.',
        'We do not collect any personal information about individuals located outside the United States.',
        'As you reside outside the U.S., we do not hold any records on you.',
        'Our database contains US consumers only.',
        'Our privacy request process only applies to residents of certain US states.',
    ]
    NOT_IT = {
        'Your data has been deleted. California residents may also contact the Attorney General.': 'done',
        'We have received your request and will respond within 45 days. California residents have additional rights.': 'received',
        'We found no records matching your information.': 'no_record',
        'We are unable to process requests of this kind.': 'refused',
        'We use your data only to provide our services to you.': 'unclear',
        'Please send us only the details in your original request, which we will review.': 'received',
    }

    def test_wordings(self):
        for text in self.WORDINGS:
            self.assertEqual(replies.classify(text), 'out_of_region', text)
        for text, kind in self.NOT_IT.items():
            self.assertEqual(replies.classify(text), kind, text)

    def reply_for(self, place):
        self.person('california')
        person.set_profile(self.state, 'Avery Exampleton', 'avery@example.com', 'Lyon', '', 'France', place)
        regions.choose(self.state, 'ca-1', include=True)  # written to by choice, then it answers
        request = tracker.prepare(self.state, 1, 'Example Broker 1')[0]
        tracker.mark_sent(self.state, [request['ref']])
        regions.choose(self.state, 'ca-1', include=False)
        return request, replies.read_reply(self.state, request['ref'], 'Re: [' + request['ref'] + ']\n\n' + self.WORDINGS[0])

    def test_someone_in_france_gets_the_request_closed_and_the_broker_set_aside(self):
        request, result = self.reply_for('eu')
        self.assertEqual(result['kind'], 'out_of_region')
        self.assertIsNone(result['answer'])
        self.assertEqual(request['state'], 'not_applicable')
        self.assertEqual(regions.marked_out(self.state, 'ca-1')['ref'], request['ref'])
        self.assertIn('Closed as not applicable', request['log'][-1])
        self.assertEqual(tracker.status(self.state)['by_state'], {'only holds people elsewhere': 1})
        request['sent_at'] = clock.now() - 400 * clock.DAY
        regions.choose(self.state, every=True)
        self.assertNotIn('ca-1', {r['broker'] for r in tracker.prepare(self.state, 99)}, 'never asked again, even with every region on')

    def test_someone_in_the_us_gets_it_read_as_a_refusal(self):
        request, result = self.reply_for('us_other')
        self.assertEqual(result['kind'], 'refused')
        self.assertEqual(request['state'], 'answered')
        self.assertIsNotNone(result['answer'])
        self.assertIsNone(regions.marked_out(self.state, 'ca-1'))
        self.assertIn('only some US residents', request['log'][-2])

    def test_it_can_be_taught(self):
        replies.teach(self.state, 'out_of_region', 'we serve american households exclusively')
        self.assertEqual(replies.classify('Hello. We serve American households exclusively.', self.state['learned']), 'out_of_region')
