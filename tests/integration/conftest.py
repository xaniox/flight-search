"""What every integration test shares."""

from __future__ import annotations

import pytest
from web_client import freeze_today


@pytest.fixture(autouse=True)
def fixed_today(monkeypatch):
    """The browser server and ``next_friday`` start from the same fixed day."""
    freeze_today(monkeypatch)
