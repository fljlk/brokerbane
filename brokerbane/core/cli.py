"""The command line: every command, its options, and the entry point."""

import argparse
import sys

from . import commands, errors, mcp_server, menu, prompts, registry, replies, roster, storage, tracker


# Every command: its name, what it does, and what it takes.
COMMANDS = [
    ('setup', 'tell it who you are', []), ('brokers', 'download the public list of data brokers', []),
    ('add', 'add one broker by hand', [('name', {}), ('email', {}), ('website', dict(nargs='?', default=''))]),
    ('letters', 'write deletion letters as drafts', [('--limit', dict(type=int, default=20)), ('--match', dict(default='', help='only brokers whose name contains this text')), ('--everything', dict(action='store_true', help='for a platform you name with --match: ask for all of it, your account included'))]),
    ('apps', 'social media, shops and big tech: their pages, and how to write to one', [('text', dict(nargs='?', default=''))]),
    ('find', 'look through the broker list by name', [('text', dict(nargs='?', default=''))]),
    ('skip', 'never write to brokers whose name contains this text; with a req-... reference, leave out the broker of an unsent first letter, or set aside what waits to go for that request (REF:LABEL for one of several)', [('text', {}), ('--undo', dict(action='store_true', help='stop skipping them'))]),
    ('regions', 'which brokers can hold you, by where you live: "include NAME" writes to one outside your region, "back NAME" sets it back, "every" writes to every region, "mine" only to yours',
     [('action', dict(nargs='?', default='', choices=['', 'include', 'back', 'every', 'mine'])), ('text', dict(nargs='?', default=''))]),
    ('noid', 'a form demanded your ID: carry the request on without it', [('ref', {})]),
    ('checkform', 'read a broker\'s form and say what it would take from you, before you fill it', [('ref', {}), ('url', dict(nargs='?', default='', help='another page of their form, if the one on record is wrong'))]),
    ('send', 'send the drafts from your own mailbox', [('--limit', dict(type=int, default=20))]),
    ('forms', 'brokers with no email: their form and your details, ready to paste', [('--limit', dict(type=int, default=10)), ('--match', dict(default='', help='only brokers whose name contains this text'))]),
    ('update-list', '(maintainers) write the bundled brokers.json', [('file', dict(nargs='?', default=str(registry.BUNDLED_LIST))), ('--from', dict(dest='files', action='append', default=[], metavar='KEY=FILE', help='a registry file downloaded by hand, for example or=oregon.csv'))]),
    ('sent', 'record that you sent drafts yourself', [('refs', dict(nargs='+', help='references, or "all"; REF:LABEL when several emails wait for one request'))]),
    ('reply', 'read a broker reply and get your answer', [('ref', dict(nargs='?', help='the req-... reference; leave out if the reply contains it')), ('file', dict(nargs='?', help='file with the reply text; otherwise paste it'))]),
    ('chase', 'reminders and complaint routes', []), ('share', 'print what you taught it, with nothing about you in it, to post as an issue', []),
    ('teach', 'it misread a reply: tell it what a few words meant, and it reads the next one itself', [('kind', {}), ('phrase', {})]),
    ('auto', 'the whole routine in one command; put it on a schedule', [('--limit', dict(type=int, default=20, help='how many new letters each run (default 20)')), ('--send', dict(action='store_true', help='also send, using the app password in FDB_SMTP_PASS')), ('--inbox', dict(action='store_true', help='also read replies from your mailbox, with the same app password'))]),
    ('inbox', 'read the brokers\' replies straight from your own mailbox; it only looks', []),
    ('status', 'where things stand', []), ('more', 'free official steps beyond brokers, for where you live', []), ('mcp', 'run as an MCP server for your AI', []),
]


def main(argv=None):
    try:
        return run_cli(argv)
    except errors.QuitRequested:
        return 0


def run_cli(argv=None):
    parser = argparse.ArgumentParser(prog='brokerbane cli', description='Make data brokers delete you. Run with no command for the menu.')
    sub = parser.add_subparsers(dest='command')
    for name, text, takes in COMMANDS:
        command = sub.add_parser(name, help=text)
        for flag, options in takes:
            command.add_argument(flag, **options)
    args = parser.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):  # a console that cannot print a broker's fancy apostrophe must not crash the tool
        try:
            stream.reconfigure(errors='replace')
        except (AttributeError, ValueError):
            pass
    if args.command in (None, 'mcp', 'update-list'):
        return menu.menu() if not args.command else mcp_server.mcp_serve() if args.command == 'mcp' else commands.do_update_list(args)
    try:
        with storage.one_at_a_time():
            return run_command(args)
    except errors.Oops as problem:  # another run is at work, or the state file cannot be read
        print(problem)
        return 1


def run_command(args):
    state = storage.load()
    run = {
        'setup': lambda: commands.do_setup(state), 'brokers': lambda: commands.do_import(state), 'chase': lambda: commands.do_chase(state), 'status': lambda: prompts.show(tracker.status(state)), 'more': lambda: commands.do_more(state),
        'add': lambda: print('Added ' + roster.add_broker(state, args.name, args.email, args.website)),
        'letters': lambda: commands.do_letters(state, args.limit, args.match, args.everything), 'apps': lambda: prompts.show(roster.apps(state, args.text)), 'find': lambda: commands.do_find(state, args.text), 'skip': lambda: commands.do_skip(state, args.text, args.undo),
        'regions': lambda: commands.do_regions(state, args.action, args.text),
        'noid': lambda: commands.do_noid(state, args.ref), 'checkform': lambda: commands.do_checkform(state, args.ref, args.url), 'send': lambda: commands.do_send(state, args.limit), 'forms': lambda: commands.do_forms(state, args.limit, args.match),
        'sent': lambda: print('Marked as sent: ' + (', '.join(tracker.record_sent(state, args.refs)) or 'nothing')), 'reply': lambda: commands.do_reply(state, args.ref, args.file), 'auto': lambda: commands.do_auto(state, args.limit, args.send, args.inbox), 'inbox': lambda: commands.do_inbox(state),
        'teach': lambda: print('Learned. Rules you taught it: ' + str(replies.teach(state, args.kind, args.phrase)['rules_you_taught']) + '. Run "share" to give them to everyone.'),
        'share': lambda: print('\n'.join(replies.share(state)) or 'Nothing taught yet.'),
    }
    return (commands.attempt(run[args.command]), storage.save(state))[0]
