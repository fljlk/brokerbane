"""Shared test helpers: a gateway over a temporary data directory, made-up people and a stand-in mail server."""
from __future__ import annotations

import smtplib
from typing import Any

from brokerbane.core import regions, roster, storage

# A made-up registry, in the California CSV's own shape (the same one the core's tests use).
REGISTRY = (
    '﻿Broker ID,Data broker name:,"Doing Business As (DBA)\n if applicable:",Data broker primary website:,'
    'Data broker primary contact email address:,Data broker country:,'
    "Data broker's primary website that contains details on how consumers can exercise their CA Consumer Privacy rights:\n"
    + ''.join(f'{n},Example Broker {n},,https://broker{n}.example.com,Privacy@Broker{n}.example.com,US,https://broker{n}.example.com/privacy\n'
              for n in range(1, 31))
)

PROFILE = {'name': 'Avery Exampleton', 'email': 'avery@example.com', 'city': 'Sampleville', 'region': 'CA', 'country': 'USA', 'place': 'california'}


def make_gateway(db, people, vault):
    from brokerbane.engine import EngineGateway

    return EngineGateway(db, people, vault)


def set_up_person(gateway, person_id: str, profile: dict[str, Any] | None = None) -> None:
    """Profile through the real tool, then the made-up registry (no network)."""
    gateway.call_tool(person_id, 'fdb_setup', dict(profile or PROFILE))

    def load_registry():
        with storage.one_at_a_time():
            state = storage.load()
            roster.import_registry(state, REGISTRY)
            if state['profile']['place'] not in regions.US:  # the made-up registry is Californian: write to every region
                regions.choose(state, every=True)
            storage.save(state)
    gateway.run(person_id, load_registry)


def stand_in_smtp(monkeypatch, seen: dict[str, Any], on_login=None, on_send=None):
    class Server:
        def __init__(self, host, port, local_hostname=None, timeout=None, context=None):
            seen['host'] = (host, port)

        def __enter__(self):
            return self

        def __exit__(self, *problem):
            return False

        def starttls(self, context=None):
            seen['tls'] = True

        def login(self, user, password):
            seen['login'] = (user, password)
            if on_login:
                on_login()

        def send_message(self, message):
            if on_send:
                on_send(message)  # a test makes the server refuse by raising here
            seen.setdefault('messages', []).append(message)

    monkeypatch.setattr(smtplib, 'SMTP', Server)
    monkeypatch.setattr(smtplib, 'SMTP_SSL', Server)
    import time as time_module
    monkeypatch.setattr(time_module, 'sleep', lambda seconds: None)
