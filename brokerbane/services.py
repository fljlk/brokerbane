"""Everything the service is made of, wired together once."""
from __future__ import annotations

import asyncio
import os
import threading
import time
from typing import Any

from . import classifier, registry_flags
from .actions import Actions
from .agent import Agent
from .approvals import Approvals
from .config import Settings
from .custom import CustomRemovals
from .db import Database
from .engine import EngineGateway
from .errors import Problem, VaultLocked
from .events import EventBus
from .inbox import InboxTracking
from .journal import Journal
from .llm import ConnectionConfig, make_provider
from .llm.presets import disclosure, get_preset
from .oauth import MicrosoftAuth
from .people import People
from .places import PlaceSearch
from .reports import Reports
from .sender import Sender
from .tasks import TaskRunner
from .vault import IDLE_CHOICES, SecretStore

LLM_FIELDS = ('kind', 'base_url', 'model')
ENV_LLM = {'kind': 'llm_kind', 'base_url': 'llm_base_url', 'model': 'llm_model'}


class Services:
    def __init__(self, settings: Settings, *, network: bool = True, provider_factory: Any = None, fetcher: Any = None):
        self.settings = settings
        self.network = network
        self.db = Database(settings.data_dir / 'brokerbane.db')
        self.vault = SecretStore.from_env(settings.data_dir / 'secrets.json')
        self.vault.idle_seconds = IDLE_CHOICES.get(self.db.get_setting('vault_idle') or 'restart')
        self.vault.on_unlock = self.resume_waiting
        self.people = People(self.db, settings, self.vault)
        first = self.people.ensure_one('Me')
        self.vault.set_first_person(first.id)
        env_mail = {'smtp_host': os.environ.get('FDB_SMTP_HOST'), 'smtp_port': os.environ.get('FDB_SMTP_PORT'),
                    'smtp_user': os.environ.get('FDB_SMTP_USER'), 'smtp_ssl': os.environ.get('FDB_SMTP_SSL') == '1' or None,
                    'imap_host': os.environ.get('FDB_IMAP_HOST')}
        self.journal = Journal(self.db)
        self.gateway = EngineGateway(self.db, self.people, self.vault, self.journal, env_mail=env_mail,
                                     mail_auth=MicrosoftAuth(self.db, self.vault, settings.ms_client_id))
        self.bus = EventBus()
        self.places = PlaceSearch(self.db)
        self.custom = CustomRemovals(self.db, self.gateway, fetcher)
        self.reports = Reports(self.db, self.gateway, self.journal)
        self.actions = Actions(self)
        self.approvals = Approvals(self)
        self.agent = Agent(self)
        self.tasks = TaskRunner(self)
        self.pacing = self.gateway.pacing  # the sending limits (pacing.py)
        self.sender = Sender(self)         # approved batches, sent one letter at a time
        self.inbox = InboxTracking(self)   # reading replies from the chosen folders
        self.provider_factory = provider_factory or make_provider
        self.llm_transport = None  # an httpx transport for model lists, discovery and OpenRouter sign-in (tests)
        self.classifier_transport = None  # a synchronous httpx transport for the reply classifier (tests)
        self.gateway.classifier = lambda: classifier.make_hook(self)  # the reply classifier, for each core operation
        for found in self.people.list():
            self.tasks.ensure_report_task(found.id)
        self._flags_lock = threading.Lock()

    # instance settings
    def autonomy(self) -> str:
        return 'autonomous' if self.db.get_setting('autonomy') == 'autonomous' else 'ask'

    def set_autonomy(self, value: str) -> None:
        if value not in ('ask', 'autonomous'):
            raise Problem('Autonomy is "ask" or "autonomous".')
        self.db.set_setting('autonomy', value)

    def timezone(self) -> str:
        return self.settings.timezone or self.db.get_setting('timezone') or 'UTC'

    def set_timezone(self, value: str) -> None:
        from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
        if self.settings.timezone:
            raise Problem('The time zone is set by the environment (BROKERBANE_TZ).')
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError):
            raise Problem('Unknown time zone: ' + str(value)) from None
        self.db.set_setting('timezone', value)

    # the language model
    def llm_settings(self) -> dict[str, Any]:
        saved = dict(self.db.get_setting('llm', {}) or {})
        locked = []
        for field in LLM_FIELDS:
            env_value = getattr(self.settings, ENV_LLM[field])
            if env_value:
                saved[field] = env_value
                locked.append(field)
        key_source = self.vault.llm_key_source()
        base_url = saved.get('base_url') or ''
        if saved.get('kind') == 'anthropic' and not base_url:
            base_url = 'https://api.anthropic.com'
        said = disclosure(base_url)
        return {
            'preset': saved.get('preset'), 'kind': saved.get('kind'), 'base_url': saved.get('base_url') or '', 'model': saved.get('model') or '',
            'key_set': bool(key_source), 'key_source': key_source, 'locked': locked, 'configured': self.llm_configured(),
            'local': bool(said and said['local']),
            'disclosure': said['text'] if said and saved.get('kind') else None,
        }

    def save_llm(self, values: dict[str, Any]) -> dict[str, Any]:
        current = dict(self.db.get_setting('llm', {}) or {})
        preset = get_preset(values['preset']) if values.get('preset') else None
        for field in LLM_FIELDS:
            if field in values and values[field] is not None:
                current[field] = str(values[field]).strip()
            elif preset and field in ('kind', 'base_url') and not current.get(field):
                current[field] = preset[field]
        if values.get('preset'):
            current['preset'] = values['preset']
        if current.get('kind') not in (None, '', 'openai', 'anthropic'):
            raise Problem('The kind is "openai" (any OpenAI-compatible endpoint) or "anthropic".')
        self.db.set_setting('llm', current)
        if 'api_key' in values:
            if values['api_key'] is None or values.get('remove_key'):
                self.vault.set_llm_api_key(None)
            elif str(values['api_key']).strip():
                self.vault.set_llm_api_key(str(values['api_key']).strip())
        return self.llm_settings()

    def llm_config(self, overrides: dict[str, Any] | None = None) -> ConnectionConfig | None:
        saved = dict(self.db.get_setting('llm', {}) or {})
        for field in LLM_FIELDS:
            env_value = getattr(self.settings, ENV_LLM[field])
            if env_value:
                saved[field] = env_value
        for key, value in (overrides or {}).items():
            if key in LLM_FIELDS and value not in (None, ''):
                saved[key] = value
        kind, model = saved.get('kind'), saved.get('model')
        if kind not in ('openai', 'anthropic') or not model or (kind == 'openai' and not saved.get('base_url')):
            return None
        key = (overrides or {}).get('api_key') or self.vault.llm_api_key()
        return ConnectionConfig(kind=kind, base_url=saved.get('base_url') or None, model=model, api_key=key or None,
                                timeout=self.settings.llm_timeout)

    def make_provider(self, config: ConnectionConfig) -> Any:
        return self.provider_factory(config)

    def llm_configured(self) -> bool:
        try:
            return self.llm_config() is not None
        except VaultLocked:
            return True  # a key is stored; the vault is only locked

    # work that waited for the vault
    def resume_waiting(self) -> None:
        """The vault was unlocked: tasks and agent runs that waited for it carry on (on the event loop, from any thread)."""
        loop = self.bus._loop
        if loop is None or loop.is_closed():
            return
        loop.call_soon_threadsafe(self._resume_waiting_now)

    def _resume_waiting_now(self) -> None:
        self.tasks.resume_waiting()
        self.agent.resume_waiting()

    # people
    def add_person(self, display_name: str) -> Any:
        found = self.people.create(display_name)
        self.tasks.ensure_report_task(found.id)
        return found

    # registry disclosures, refreshed in the background with the broker list
    def refresh_registry_flags_soon(self, force: bool = False) -> None:
        if not self.network:
            return
        last = self.db.scalar('SELECT MAX(fetched_at) FROM registry_flags') or 0
        if not force and time.time() - last < 86400:
            return

        def work() -> None:
            if self._flags_lock.acquire(blocking=False):
                try:
                    registry_flags.refresh(self.db)
                finally:
                    self._flags_lock.release()
        threading.Thread(target=work, daemon=True, name='registry-flags').start()

    # lifecycle
    async def startup(self) -> None:
        self.bus.bind(asyncio.get_running_loop())
        self.gateway.reconcile_all()
        self.agent.interrupted_on_start()
        self.tasks.start_scheduler()
        self.refresh_registry_flags_soon()

    async def shutdown(self) -> None:
        await self.tasks.stop_scheduler()
        self.db.close()
