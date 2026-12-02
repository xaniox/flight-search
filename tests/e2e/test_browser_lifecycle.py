"""The browser stops using the test server before its worker gates are released."""

import pytest
from playwright.sync_api import Page


@pytest.fixture
def teardown_events():
    events = []
    yield events
    assert events == ["page closed", "flight gates released"]


@pytest.fixture
def flight_gates(flight_gates, teardown_events, monkeypatch):
    release_all = flight_gates.release_all

    def record_release():
        teardown_events.append("flight gates released")
        release_all()

    monkeypatch.setattr(flight_gates, "release_all", record_release)
    return flight_gates


def test_page_closes_before_flight_gates_are_released(
    teardown_events, page: Page, app_url: str
):
    page.on("close", lambda _: teardown_events.append("page closed"))
    response = page.goto(app_url)
    assert response is not None and response.ok
