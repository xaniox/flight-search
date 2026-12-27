"""Call the shared market comparison without starting a browser server."""

from threading import Event

from cache_db import NOW, Clock, clocked_store, query
from fake_flights import use_provider
from fake_markets import MARKET_DE, MARKET_US, opened_browsers, option

from flight_search.config import SearchSettings
from flight_search.market_compare import plan_market_comparison, target_for_flights
from flight_search.market_comparison import run_market_comparison
from flight_search.markets import Market


def test_a_cancel_while_searching_keeps_the_answers_of_started_requests(
    monkeypatch, tmp_path
):
    """Google was asked already, so its answer counts; no further market is asked."""
    outbound = option()
    settings = SearchSettings(country=MARKET_DE.code, currency=outbound.currency)
    target = target_for_flights(outbound, None, adults=settings.adults)
    markets = (MARKET_DE, MARKET_US, Market("FR", "France"))
    plan = plan_market_comparison(target, markets)
    second_started, cancelled = Event(), Event()
    asked = []

    def answer(*args, **kwargs):
        market = args[4].country
        asked.append(market)
        if market == MARKET_DE.code:
            assert second_started.wait(timeout=10)
        else:
            second_started.set()
            assert cancelled.wait(timeout=10)
        return [outbound]

    def cancel_after_the_first_answer(phase: str, done: int, total: int) -> None:
        if done:
            cancelled.set()

    use_provider(monkeypatch, answer)
    opened_browsers(monkeypatch)
    with clocked_store(tmp_path, Clock()) as history:
        result = run_market_comparison(
            plan,
            settings,
            history=history,
            started_at=NOW,
            concurrency=2,
            thorough=False,
            all_markets=True,
            cancel=cancelled,
            on_phase=cancel_after_the_first_answer,
            settle=cancelled.is_set,
        )

    assert result.status == "cancelled"
    assert sorted(asked) == ["DE", "US"]
    priced = [("DE", "priced"), ("US", "priced")]
    rows = result.payload["markets"]
    assert sorted((row["code"], row["status"]) for row in rows) == priced
    stored = "SELECT market, shopping_status FROM market_leg ORDER BY market"
    assert query(tmp_path, stored) == priced
