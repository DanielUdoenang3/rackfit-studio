from typing import Optional

from app.services.providers.clothsy import ClothsyProvider, ProviderResult
from app.utils.settings import settings

_provider: Optional[ClothsyProvider] = None


def get_provider() -> Optional[ClothsyProvider]:
    """The Clothsy client, or None in simulated or off mode."""
    global _provider
    if settings.photo_mode != "live":
        return None
    if _provider is None:
        _provider = ClothsyProvider(settings.CLOTHSY_API_KEY, settings.CLOTHSY_BASE_URL)
    return _provider


def set_provider(provider: Optional[ClothsyProvider]) -> None:
    global _provider
    _provider = provider


async def close_provider() -> None:
    global _provider
    if _provider is not None:
        await _provider.close()
    _provider = None


__all__ = ["ClothsyProvider", "ProviderResult", "get_provider", "set_provider", "close_provider"]
