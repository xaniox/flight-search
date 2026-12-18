"""The paid fallback providers (ADR 0018).

``PAID_CLIENTS`` maps each name of ``settings_file.PAID_PROVIDERS`` to its
client module, which holds the provider's ``LABEL`` and makes its
``LegTransport`` (``make_transport(api_key, stops)``).
"""

from __future__ import annotations

from types import ModuleType

from flight_search import searchapi_api, serpapi_api
from flight_search.settings_file import PAID_PROVIDERS

PAID_CLIENTS: dict[str, ModuleType] = dict(
    zip(PAID_PROVIDERS, (serpapi_api, searchapi_api), strict=True)
)
"""The client module of each paid provider. Its functions are looked up on
each call, so a test replaces them in the module."""


def label(name: str) -> str:
    """The name of the paid provider ``name`` in user-visible text."""
    return PAID_CLIENTS[name].LABEL
