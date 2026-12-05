import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

# No test may reach a registry, a mail server or a model: the engine falls back to its bundled list.
for name in ('FDB_SMTP_PASS', 'BROKERBANE_LLM_API_KEY', 'BROKERBANE_PASSWORD', 'BROKERBANE_LLM_KIND',
             'BROKERBANE_LLM_BASE_URL', 'BROKERBANE_LLM_MODEL', 'BROKERBANE_DATA', 'FDB_HOME'):
    os.environ.pop(name, None)


@pytest.fixture
def settings(tmp_path):
    from brokerbane.config import Settings

    return Settings.from_env(data_dir=tmp_path / 'data')


@pytest.fixture
def db(settings):
    from brokerbane.db import Database

    database = Database(settings.data_dir / 'brokerbane.db')
    yield database
    database.close()


@pytest.fixture
def vault(settings):
    from brokerbane.vault import SecretStore

    return SecretStore(settings.data_dir / 'secrets.json')


@pytest.fixture
def people(db, settings, vault):
    from brokerbane.people import People

    return People(db, settings, vault)
