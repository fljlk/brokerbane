"""The command line: every command answers in plain words, never a stack trace."""

import contextlib
import io
import json
import smtplib
import sys
from pathlib import Path
from unittest import mock

from brokerbane.core import cli, mcp_server, outbound, person, replies, roster, storage

from .support import FdbCase


class CliTests(FdbCase):
    def test_nothing_ends_in_a_stack_trace(self):
        def run(argv, typed=()):
            answers, shown = iter(typed), io.StringIO()

            def typing(prompt=''):
                try:
                    return next(answers)
                except StopIteration:
                    raise EOFError
            with mock.patch('builtins.input', typing), contextlib.redirect_stdout(shown):
                code = cli.main(argv)
            return code, shown.getvalue()

        self.assertEqual(run([], ['9', 'x'])[0], None, 'the menu ends quietly when input ends')
        code, shown = run(['setup'], ['Avery Exampleton'])
        self.assertEqual(code, 130)
        self.assertIn('Stopped. Nothing was lost.', shown)
        self.assertEqual(run(['letters'])[0], 1, 'a command before setup explains itself')
        self.assertIn('app password, not your normal one', outbound.explain(smtplib.SMTPAuthenticationError(535, b'no')))

    def test_a_console_that_cannot_print_a_broker_name_does_not_crash(self):
        person.set_profile(self.state, 'Avery Exampleton', 'avery@example.com', '', '', '', 'other')
        roster.add_broker(self.state, 'Caf\u00e9 Data \u2019Broker\u2019', 'privacy@broker.example.com')
        storage.save(self.state)
        plain = io.TextIOWrapper(io.BytesIO(), encoding='ascii')
        with mock.patch.object(sys, 'stdout', plain):
            self.assertEqual(cli.main(['letters']), 0)

    def test_the_new_choices_work_from_the_command_line_and_for_an_ai(self):
        self.person()
        storage.save(self.state)
        with contextlib.redirect_stdout(io.StringIO()) as shown:
            self.assertEqual(cli.main(['find', 'broker 7']), 0)
            self.assertEqual(cli.main(['skip', 'broker 7']), 0)
            self.assertEqual(cli.main(['letters', '--limit', '50', '--match', 'broker']), 0)
            self.assertEqual(cli.main(['skip', 'broker 7', '--undo']), 0)
        text = shown.getvalue()
        self.assertIn('Example Broker 7  <privacy@broker7.example.com>  not asked yet', text)
        self.assertIn('Skipping 1 brokers: Example Broker 7', text)
        self.assertIn('Wrote 29 letters', text)
        self.assertIn('any second email, locality, region and country or territory you supplied', text)
        result = mcp_server.mcp_reply({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call', 'params': {'name': 'fdb_find_brokers', 'arguments': {'text': 'broker 7'}}})['result']
        self.assertFalse(result['isError'])
        self.assertEqual(json.loads(result['content'][0]['text'])['brokers'][0]['status'], 'not asked yet')
        result = mcp_server.mcp_reply({'jsonrpc': '2.0', 'id': 2, 'method': 'tools/call', 'params': {'name': 'fdb_form_demands_id', 'arguments': {'ref': 'req-nope'}}})['result']
        self.assertTrue(result['isError'])

    def test_cli_forms_supports_match(self):
        self.person('california')
        for key, name in (('form-a', 'Alpha Forms Inc'), ('form-b', 'Beta Lookup LLC'), ('form-c', 'Gamma Forms Ltd')):
            self.state['brokers'][key] = {'name': name, 'email': '', 'website': 'https://' + key + '.example.com'}
        storage.save(self.state)
        with contextlib.redirect_stdout(io.StringIO()) as shown:
            self.assertEqual(cli.main(['forms', '--match', 'nobody']), 0)
        self.assertIn('matching "nobody"', shown.getvalue())
        with contextlib.redirect_stdout(io.StringIO()) as shown:
            self.assertEqual(cli.main(['forms', '--match', 'beta']), 0)
        self.assertIn('1 brokers insist on their own form', shown.getvalue())
        loaded = storage.load()
        self.assertEqual([loaded['brokers'][r['broker']]['name'] for r in loaded['requests'].values()], ['Beta Lookup LLC'])
        page = Path(storage.home(), 'outbox', 'forms.html').read_text(encoding='utf-8')
        self.assertIn('Beta Lookup LLC', page)
        self.assertNotIn('Alpha Forms Inc', page)
        self.assertNotIn('Gamma Forms Ltd', page)

    def test_cli_sent_all_records_and_reports_queued_follow_up_mail(self):
        request = self.sent_request('california')
        ref = request['ref']
        replies.read_reply(self.state, ref, 'Please send a copy of your passport.')
        self.assertEqual([m['label'] for m in self.state['mail']], ['answer-wants_id'])
        storage.save(self.state)
        with contextlib.redirect_stdout(io.StringIO()) as shown:
            self.assertEqual(cli.main(['sent', 'all']), 0)
        output = shown.getvalue()
        self.assertIn('Marked as sent: ' + ref + ' (answer-wants_id)', output)
        self.assertNotIn('nothing', output)
        reloaded = storage.load()
        self.assertEqual(reloaded['mail'], [])
        self.assertTrue(any('Answer wants id sent.' in entry for entry in reloaded['requests'][ref]['log']))
