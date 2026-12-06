import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

# No test may reach a registry, a mail server or a model: the engine falls back to its bundled list.
for name in ('FDB_SMTP_PASS', 'BROKERBANE_LLM_API_KEY', 'BROKERBANE_PASSWORD', 'BROKERBANE_LLM_KIND',
             'BROKERBANE_LLM_BASE_URL', 'BROKERBANE_LLM_MODEL', 'BROKERBANE_DATA', 'FDB_HOME', 'BROKERBANE_CLASSIFIER_API_KEY',
             *('BROKERBANE_CLASSIFIER_' + field.upper() for field in ('enabled', 'kind', 'base_url', 'model', 'mode',
                                                                      'threshold', 'timeout', 'remote_ok'))):
    os.environ.pop(name, None)


@pytest.fixture(autouse=True)
def cheap_vault_key(monkeypatch):
    """The vault's key derivation is deliberately slow; tests use the same code with a small cost."""
    monkeypatch.setattr('brokerbane.vault.KDF_N', 2 ** 10)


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

    store = SecretStore(settings.data_dir / 'secrets.json')
    store.unlock('a long test passphrase')  # created and open, as after the first sign-in
    return store


@pytest.fixture
def people(db, settings, vault):
    from brokerbane.people import People

    return People(db, settings, vault)
