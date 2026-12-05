"""LLM connections: an OpenAI-compatible adapter, an Anthropic Messages adapter and the presets."""
from .base import (
    Completion,
    ConnectionConfig,
    Provider,
    ProviderError,
    TestResult,
    ToolCall,
    ToolSpec,
    make_provider,
)
from .presets import PRESETS, is_local

__all__ = [
    'PRESETS',
    'Completion',
    'ConnectionConfig',
    'Provider',
    'ProviderError',
    'TestResult',
    'ToolCall',
    'ToolSpec',
    'is_local',
    'make_provider',
]
