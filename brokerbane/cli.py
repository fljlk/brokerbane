"""Command line.

    brokerbane serve                       the dashboard, the agent and the task runner
    brokerbane cli [--person ID] ...       the removal core's own command line, for one person of the household
    brokerbane mcp [--person ID]           the removal core's MCP server over stdio, for an outside AI client
    brokerbane people                      the people in this instance and their ids
    brokerbane vault export --plain        write the secrets as a plain v1 file, to go back to the previous release
    brokerbane vault reset                 forgotten password: discard every stored secret and the password
"""
from __future__ import annotations

import argparse
import os
import sys

from . import __version__

SHUTDOWN_WAIT = 5  # seconds a stop waits for open connections before closing them


def _serve(args: argparse.Namespace) -> int:
    import uvicorn

    from .app import create_app
    from .config import Settings

    settings = Settings.from_env(data_dir=args.data, port=args.port, host=args.host)
    app = create_app(settings)
    # A dashboard tab keeps the live updates stream open for as long as it is open, so a stop waits only this long for
    # connections to close: a service manager (StartOS, systemd, Docker) otherwise kills the process when its own wait runs out.
    uvicorn.run(app, host=settings.host, port=settings.port, log_level=args.log_level, proxy_headers=True,
                forwarded_allow_ips=os.environ.get('BROKERBANE_TRUSTED_PROXIES', '127.0.0.1'),
                timeout_graceful_shutdown=SHUTDOWN_WAIT)
    return 0


def _open_vault(services, person_id: str, may_ask: bool) -> None:
    """The stored mailbox password sits in the vault. Open it with BROKERBANE_PASSWORD, or by asking on a terminal.
    Without it the core falls back to its own message and prompt for an app password."""
    if not services.vault.needs_unlock(person_id):
        return
    password = os.environ.get('BROKERBANE_PASSWORD') or None
    if password is None and may_ask and sys.stdin.isatty():
        import getpass
        password = getpass.getpass('Sign-in password (opens the vault with your mailbox password; empty to skip): ') or None
    if password:
        try:
            services.vault.unlock(password)
        except Exception as problem:
            print(getattr(problem, 'message', str(problem)), file=sys.stderr)


def _context(args: argparse.Namespace):
    """The core context for the chosen person, built the same way the service builds it."""
    from .config import Settings
    from .services import Services

    services = Services(Settings.from_env(data_dir=args.data), network=False)
    person = services.people.get(args.person) if args.person else services.people.first()
    if person is None:
        listed = ', '.join(p.id + ' (' + p.display_name + ')' for p in services.people.list())
        print('No such person. People in this instance: ' + listed, file=sys.stderr)
        return services, None
    _open_vault(services, person.id, may_ask=args.command == 'cli')
    ctx = services.gateway.context_for(person.id)
    # On the command line the core's own messages apply (it asks for a password when one is needed).
    from dataclasses import replace
    if services.vault.needs_unlock(person.id):  # still locked: no stored password, so the core asks for one
        ctx = replace(ctx, mail=replace(ctx.mail, password=None))
    return services, replace(ctx, service=False)


def _core(args: argparse.Namespace, rest: list[str]) -> int:
    from .core import cli as core_cli
    from .core import context, storage

    services, ctx = _context(args)
    if ctx is None:
        return 1
    with context.use(ctx):
        try:
            code = core_cli.main(rest) or 0
        finally:
            for found in services.people.list():
                if found.id == (args.person or services.people.first().id):
                    services.journal.record(found.id, storage.load(), late=True)
    return int(code)


def _mcp(args: argparse.Namespace) -> int:
    from .core import context, mcp_server

    _services, ctx = _context(args)
    if ctx is None:
        return 1
    with context.use(ctx):
        mcp_server.mcp_serve()
    return 0


def _people(args: argparse.Namespace) -> int:
    from .config import Settings
    from .services import Services

    services = Services(Settings.from_env(data_dir=args.data), network=False)
    for found in services.people.list():
        print(found.id + '  ' + found.display_name)
    return 0


def _vault_path(args: argparse.Namespace):
    from .config import Settings

    return Settings.from_env(data_dir=args.data).data_dir / 'secrets.json'


def _vault_export(args: argparse.Namespace) -> int:
    """Write the vault in the v1 layout. Plain text on disk: it asks for the sign-in password, then for a confirmation."""
    import getpass
    import json
    from pathlib import Path

    from .errors import Problem
    from .vault import SecretStore

    if not args.plain:
        print('Add --plain to confirm you want the secrets written unencrypted.', file=sys.stderr)
        return 2
    store = SecretStore(_vault_path(args))
    target = Path(args.out)
    print('This writes every stored secret (mailbox passwords, the model key) as plain text to ' + str(target) + '.')
    print('Use it only to go back to the previous release; delete the file as soon as it is in place.')
    try:
        plain = store.export_plain(getpass.getpass('Sign-in password: '))
    except Problem as problem:
        print(problem.message, file=sys.stderr)
        return 1
    if input('Type "export" to write the plain file: ').strip() != 'export':
        print('Nothing was written.')
        return 1
    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'w', encoding='utf-8') as handle:
        json.dump(plain, handle, indent=1)
    print('Written. Stop the service, then put the file at ' + str(store.path) + ' (replacing the vault) before starting the previous release.')
    return 0


def _vault_reset(args: argparse.Namespace) -> int:
    """Forgotten password: the vault cannot be opened, so the secrets and the password go, and the next visit sets a new one."""
    from .config import Settings
    from .db import Database
    from .vault import SecretStore

    settings = Settings.from_env(data_dir=args.data)
    print('This discards every stored secret (mailbox passwords, the model key) and the sign-in password, and signs everyone out.')
    print('Your people, letters and history stay. You will choose a new password on the next visit and enter the secrets again.')
    if input('Type "reset" to continue: ').strip() != 'reset':
        print('Nothing was changed.')
        return 1
    SecretStore(settings.data_dir / 'secrets.json').forget_everything()
    db = Database(settings.data_dir / 'brokerbane.db')
    try:
        db.execute('DELETE FROM sessions')
    finally:
        db.close()
    print('Done. Start the service and open the dashboard to choose a new password.')
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog='brokerbane', description='Self-hosted data broker removal: agent, dashboard and task runner.')
    parser.add_argument('--version', action='version', version='brokerbane ' + __version__)
    parser.add_argument('--data', help='data directory (default: $BROKERBANE_DATA or ~/.brokerbane)')
    sub = parser.add_subparsers(dest='command')

    serve = sub.add_parser('serve', help='run the dashboard, the agent and the task runner')
    serve.add_argument('--host', help='address to listen on (default: $BROKERBANE_HOST or 127.0.0.1)')
    serve.add_argument('--port', type=int, help='port (default: $BROKERBANE_PORT or 8080)')
    serve.add_argument('--log-level', default='info')

    core = sub.add_parser('cli', help='the removal core\'s own command line, for one person (try: brokerbane cli --help)', add_help=False)
    core.add_argument('--person', help='person id (default: the first person; see "brokerbane people")')
    mcp = sub.add_parser('mcp', help='the removal core\'s MCP server over stdio, for one person')
    mcp.add_argument('--person', help='person id (default: the first person)')
    sub.add_parser('people', help='list the people in this instance')
    vault = sub.add_parser('vault', help='export the secrets for a rollback, or reset a forgotten password')
    vault_sub = vault.add_subparsers(dest='vault_command', required=True)
    export = vault_sub.add_parser('export', help='write the secrets as a plain file in the v1 layout')
    export.add_argument('--plain', action='store_true', help='confirm that the file is written unencrypted')
    export.add_argument('--out', default='secrets.plain.json', help='where to write it (default: ./secrets.plain.json)')
    vault_sub.add_parser('reset', help='discard every secret and the password (for a forgotten password)')

    args, rest = parser.parse_known_args(argv)
    if args.command == 'cli':
        return _core(args, rest)
    if rest:
        parser.error('unrecognized arguments: ' + ' '.join(rest))
    if args.command == 'serve':
        return _serve(args)
    if args.command == 'mcp':
        return _mcp(args)
    if args.command == 'people':
        return _people(args)
    if args.command == 'vault':
        return _vault_export(args) if args.vault_command == 'export' else _vault_reset(args)
    parser.print_help()
    return 0


if __name__ == '__main__':
    sys.exit(main())
