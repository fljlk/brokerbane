"""Command line.

    brokerbane serve                       the dashboard, the agent and the task runner
    brokerbane cli [--person ID] ...       the removal core's own command line, for one person of the household
    brokerbane mcp [--person ID]           the removal core's MCP server over stdio, for an outside AI client
    brokerbane people                      the people in this instance and their ids
"""
from __future__ import annotations

import argparse
import os
import sys

from . import __version__


def _serve(args: argparse.Namespace) -> int:
    import uvicorn

    from .app import create_app
    from .config import Settings

    settings = Settings.from_env(data_dir=args.data, port=args.port, host=args.host)
    app = create_app(settings)
    uvicorn.run(app, host=settings.host, port=settings.port, log_level=args.log_level, proxy_headers=True,
                forwarded_allow_ips=os.environ.get('BROKERBANE_TRUSTED_PROXIES', '127.0.0.1'))
    return 0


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
    ctx = services.gateway.context_for(person.id)
    # On the command line the core's own messages apply (it asks for a password when one is needed).
    from dataclasses import replace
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
    parser.print_help()
    return 0


if __name__ == '__main__':
    sys.exit(main())
