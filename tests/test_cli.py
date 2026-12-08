import json

from helpers import PROFILE

from brokerbane.cli import main
from brokerbane.config import Settings
from brokerbane.services import Services


def test_cli_status_reads_the_same_data_the_service_shows(tmp_path, capsys):
    data = tmp_path / 'data'
    s = Services(Settings.from_env(data_dir=data), network=False)
    person = s.people.first().id
    s.gateway.call_tool(person, 'fdb_setup', dict(PROFILE))
    s.db.close()
    assert main(['--data', str(data), 'cli', 'status']) == 0
    out = capsys.readouterr().out
    assert 'Avery Exampleton' in out


def test_cli_for_an_unknown_person(tmp_path, capsys):
    assert main(['--data', str(tmp_path / 'd'), 'cli', '--person', 'nobody', 'status']) == 1
    assert 'No such person' in capsys.readouterr().err


def test_people_lists_ids(tmp_path, capsys):
    assert main(['--data', str(tmp_path / 'd'), 'people']) == 0
    assert capsys.readouterr().out.strip().endswith('Me')


def test_mcp_initialize_for_a_person(tmp_path, capsys, monkeypatch):
    import io
    monkeypatch.setattr('sys.stdin', io.StringIO(json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': {}}) + '\n'))
    assert main(['--data', str(tmp_path / 'd'), 'mcp']) == 0
    reply = json.loads(capsys.readouterr().out.strip().splitlines()[0])
    assert reply['result']['serverInfo']['name'] == 'brokerbane'


def test_serve_stops_without_waiting_on_open_dashboards(tmp_path, monkeypatch):
    """A dashboard tab holds the live updates stream open: a stop closes it after a few seconds instead of waiting until
    the service manager kills the process."""
    import uvicorn

    from brokerbane import cli

    seen = {}
    monkeypatch.setattr(uvicorn, 'run', lambda app, **options: seen.update(options))
    assert main(['--data', str(tmp_path / 'd'), 'serve', '--port', '8099']) == 0
    assert seen['timeout_graceful_shutdown'] == cli.SHUTDOWN_WAIT <= 10
    assert seen['port'] == 8099
