"""Configuration. Precedence: environment, then values saved in Settings, then defaults."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

# The reply classifier's settings that the environment can set, each read from BROKERBANE_CLASSIFIER_<NAME>. Its API key
# (BROKERBANE_CLASSIFIER_API_KEY) is read by the vault, like the model's key.
CLASSIFIER_ENV = ('enabled', 'kind', 'base_url', 'model', 'mode', 'threshold', 'timeout', 'remote_ok')


def _env(name: str) -> str | None:
    value = os.environ.get(name)
    return value if value not in (None, '') else None


@dataclass
class Settings:
    data_dir: Path
    host: str = '127.0.0.1'
    port: int = 8080
    password: str | None = None          # BROKERBANE_PASSWORD; when set, sign-in uses it and it cannot be changed
    timezone: str | None = None          # BROKERBANE_TZ (or TZ); otherwise the saved setting, else UTC
    llm_kind: str | None = None
    llm_base_url: str | None = None
    llm_model: str | None = None
    llm_api_key: str | None = None
    llm_timeout: float = 120.0
    agent_step_limit: int = 24
    ms_client_id: str | None = None      # BROKERBANE_MS_CLIENT_ID: the Microsoft Entra app used to sign in to Outlook.com mailboxes
    classifier_env: dict[str, str] = field(default_factory=dict)  # BROKERBANE_CLASSIFIER_*: the reply classifier link (classifier.py)
    scheduler_interval: float = 30.0
    secure_cookies: bool | None = None   # None: decide per request from the scheme
    env_locked: set[str] = field(default_factory=set)

    @classmethod
    def from_env(cls, data_dir: str | Path | None = None, port: int | None = None, host: str | None = None) -> Settings:
        locked: set[str] = set()
        data = Path(data_dir or _env('BROKERBANE_DATA') or Path.home() / '.brokerbane').expanduser()
        values = {
            'password': _env('BROKERBANE_PASSWORD'),
            'timezone': _env('BROKERBANE_TZ') or _env('TZ'),
            'llm_kind': _env('BROKERBANE_LLM_KIND'),
            'llm_base_url': _env('BROKERBANE_LLM_BASE_URL'),
            'llm_model': _env('BROKERBANE_LLM_MODEL'),
            'llm_api_key': _env('BROKERBANE_LLM_API_KEY'),
        }
        locked |= {key for key, value in values.items() if value}
        settings = cls(
            data_dir=data,
            host=host or _env('BROKERBANE_HOST') or '127.0.0.1',
            port=int(port or _env('BROKERBANE_PORT') or 8080),
            llm_timeout=float(_env('BROKERBANE_LLM_TIMEOUT') or 120),
            agent_step_limit=int(_env('BROKERBANE_AGENT_STEPS') or 24),
            ms_client_id=_env('BROKERBANE_MS_CLIENT_ID'),
            classifier_env={field: value for field in CLASSIFIER_ENV if (value := _env('BROKERBANE_CLASSIFIER_' + field.upper()))},
            env_locked=locked,
            **values,
        )
        settings.data_dir.mkdir(parents=True, exist_ok=True)
        return settings
