"""Provider selection registry."""

from __future__ import annotations

import os

from fastapi import HTTPException

from .base import GenerationProvider
from .mock import MockProvider
from .openai import OpenAIProvider
from .provider_a import ProviderA
from .provider_b import ProviderB
from .local_gguf import LocalGGUFProvider


def get_provider(
    name: str | None = None,
) -> GenerationProvider:
    selected = (
        name
        or os.getenv("GENERATION_PROVIDER")
        or os.getenv("GENERATION_MODE", "mock")
    ).strip().lower()

    providers = {
        "mock": MockProvider,
        "openai": OpenAIProvider,
        "provider_a": ProviderA,
        "provider_b": ProviderB,
        "local_gguf": LocalGGUFProvider,
    }

    provider_class = providers.get(selected)

    if provider_class is None:
        raise HTTPException(
            status_code=500,
            detail={
                "code": "UNKNOWN_GENERATION_PROVIDER",
                "provider": selected,
                "allowed": sorted(providers),
            },
        )

    return provider_class()
