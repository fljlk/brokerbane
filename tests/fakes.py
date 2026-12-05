"""A scripted language model: it replays the completions a test gives it and records what it was sent."""
from __future__ import annotations

import asyncio
import json
from typing import Any

from brokerbane.llm import Completion, ProviderError, TestResult, ToolCall


def call(name: str, args: dict[str, Any] | None = None, ident: str | None = None) -> ToolCall:
    return ToolCall(id=ident or 'call_' + name, name=name, arguments=dict(args or {}), raw_arguments=json.dumps(args or {}))


def say(text: str) -> Completion:
    return Completion(text=text, tool_calls=[], stop_reason='end_turn')


def use(*calls: ToolCall, text: str | None = None) -> Completion:
    return Completion(text=text, tool_calls=list(calls), stop_reason='tool_use')


class ScriptedProvider:
    def __init__(self, script: list[Any] | None = None):
        self.script = list(script or [])
        self.seen: list[list[dict[str, Any]]] = []

    async def complete(self, messages, tools, *, max_tokens: int = 2048) -> Completion:
        self.seen.append(messages)
        if not self.script:
            return say('Done.')
        step = self.script.pop(0)
        if isinstance(step, Exception):
            raise step
        if step == 'hang':
            await asyncio.sleep(3600)
        return step

    async def test(self) -> TestResult:
        return TestResult(ok=True, kind='ok', message='Connected.')


def timeout() -> ProviderError:
    return ProviderError('timeout', 'The model did not answer in time.')
