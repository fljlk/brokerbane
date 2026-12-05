"""brokerbane's removal core, forked from f*ck_data_brokers (https://github.com/gary23w/f-ck_data_brokers, MIT).
See NOTICE at the root of the repository for the forked commit and what changed.

Data brokers collect your name, address and habits without asking, sell them to
strangers, and then act confused when you object. This tool makes them delete you.

No dependencies. Everything stays on your computer.

    brokerbane cli             manual mode: a menu, no AI needed
    brokerbane mcp             let your AI drive it over MCP
    brokerbane cli auto        the whole routine in one go; schedule it
    brokerbane cli --help      every command

Inside the service, every operation runs in a context (see context.py) that names the person's folder,
their mailbox settings and their re-request interval; outside one, the environment variables upstream
documents (FDB_HOME, FDB_SMTP_*, FDB_IMAP_HOST) still apply.

What it does:
  1. Gets the list of registered data brokers from official public registries.
  2. Writes each one a proper legal deletion and opt-out letter, in your name.
  3. When a broker insists on its web form, gives you the form and what to paste.
  4. Reads their replies and tells you what the excuse means and what to answer.
  5. Chases the ones that go quiet, and tells you where to complain.

What it never does: send your ID, send your street address, click their links,
get past a CAPTCHA for you, or believe a broker that says "we value your privacy".

How the code is laid out, from the bottom up:
  errors, clock, laws, addresses    plain building blocks
  context                           the person, mailbox and interval an operation runs for
  storage, person, templates        your state file, your details, the letter text
  registry                          the broker list, from registries and reviewed reports
  outbound, records, pages          sending, each request's record, the send and forms pages
  formcheck, roster, replies        reading forms, your copy of the list, reading replies
  inbound, tracker                  reading your mailbox, each request from draft to done
  mcp_server, commands, menu, cli   the ways in: an AI, a menu, the command line
  prompts, intro                    the console, and the agent on first launch
"""

from .. import __version__ as VERSION

__version__ = VERSION


def main(argv=None):
    """The core's command line (`brokerbane cli`)."""
    from .cli import main as run
    return run(argv)
