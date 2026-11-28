"""LLM provider adapters for summary generation."""

from .base import GenerationProvider, ProviderResult
from .registry import get_provider

__all__ = [
    "GenerationProvider",
    "ProviderResult",
    "get_provider",
]
