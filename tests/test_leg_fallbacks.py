"""The paid fallback chain of a leg query (ADR 0018).

``fallbacks.Fallbacks`` holds the active paid providers of one run in the
order SerpApi, SearchApi. Every fetch reads the non-empty single entries of
every paid provider, active or not (``resolve``); only a single fetch the caller allows to buy (given the
``Fallbacks``, not ``read_only`` of them) asks them, and only after Google
answered that one destination empty. The store keeps a paid entry without a
time window, so one purchase serves every window. Every test is offline:
recording fakes stand in for Google and for each provider's transport
(``fake_paid.Paid``), the store lives in ``tmp_path`` with a fake clock.
"""

from __future__ import annotations

import logging
import threading
from collections import Counter
from datetime import UTC, date, datetime, timedelta

import pytest
from cache_db import corrupt_payloads, query
from fake_flights import flight_leg, flight_option
from fake_paid import PAID_PRICE, Paid, chain

from flight_search import fallbacks as fallback_chain
from flight_search import leg_options
from flight_search.config import SearchSettings
from flight_search.fallbacks import FallbackProvider, Fallbacks, read_only
from flight_search.fli_api import RequestBudget
from flight_search.leg_options import SearchCancelled
from flight_search.store import LegQuery, open_store
from flight_search.transport import ProviderError
from flight_search.windows import HourBounds

HOUR = timedelta(hours=1)
DAY = date(2027, 3, 5)
NOW = datetime(2027, 1, 15, 12, 0, tzinfo=UTC)
SETTINGS = SearchSettings()
HOME = ("FRA",)
X, Y, Z = "BCN", "GRO", "REU"
MORNING = HourBounds(earliest_departure=6, latest_departure=11)
EVENING = HourBounds(earliest_departure=17, latest_departure=22)

FLI_PRICE = 100.0


class Clock:
    def __init__(self):
        self.now = NOW

    def __call__(self) -> datetime:
        return self.now


def row(code, price, hour=9):
    """One option from home to ``code`` departing at ``hour``."""
    when = datetime(DAY.year, DAY.month, DAY.day, hour)
    return flight_option([flight_leg(HOME[0], code, when)], price)


class Google:
    """Stands in for fli: one row per destination, none for ``empty`` ones."""

    def __init__(self, empty=frozenset()):
        self.empty = frozenset(empty)
        self.calls: list[tuple[str, ...]] = []
        self._lock = threading.Lock()

    def __call__(self, origins, destinations, day, restrictions, settings):
        with self._lock:
            self.calls.append(tuple(destinations))
        return [row(code, FLI_PRICE) for code in destinations if code not in self.empty]


def leg(codes, restrictions=None) -> LegQuery:
    return LegQuery(HOME, codes, DAY, "out", restrictions, SETTINGS)


def rows(options) -> Counter:
    return Counter((option.destination, option.price) for option in options)


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def flight_store(tmp_path, clock):
    opened = open_store(tmp_path, ttl=HOUR, clock=clock)
    yield opened
    opened.close()


def fetch(flight_store, query_, google, budget=None, **kwargs):
    return leg_options.fetch_leg_options(
        query_,
        store=flight_store,
        budget=budget or RequestBudget(None),
        transport=google,
        **kwargs,
    )


def store_paid(flight_store, code, provider, *, empty=False):
    """A paid single entry of ``code``, stored as the chain stores it."""
    price = PAID_PRICE[provider]
    options = [] if empty else [row(code, price, 8), row(code, price + 1, 19)]
    flight_store.put_leg(leg((code,), MORNING).for_fallback(provider), options)


def paid_fetch_rows(directory) -> list[tuple]:
    return query(
        directory,
        "SELECT q.provider, q.destinations, q.restrictions, f.option_count "
        "FROM leg_fetch f JOIN leg_query q ON q.id = f.query_id "
        "WHERE q.provider <> 'fli' ORDER BY f.id",
    )


# --- A paid entry has no window (store) ---------------------------------------


@pytest.mark.parametrize(
    "window", [None, MORNING, EVENING], ids=["no-window", "morning", "evening"]
)
def test_a_paid_entry_is_stored_without_a_window_and_found_by_any_window(
    flight_store, tmp_path, window
):
    flight_store.put_leg(leg((X,), MORNING).for_fallback("serpapi"), [row(X, 70.0)])

    entries = flight_store.single_fetches(leg((X,), window), ("fli", "serpapi"))

    paid = entries[X]["serpapi"]
    assert rows(flight_store.flights([paid])[paid.fetch_id]) == Counter({(X, 70.0): 1})
    assert "fli" not in entries[X]
    assert [
        (provider, restrictions)
        for provider, _destinations, restrictions, _count in paid_fetch_rows(tmp_path)
    ] == [("serpapi", "{}")]


# --- The chain of a single fetch ----------------------------------------------


def test_an_empty_google_single_buys_once_and_a_later_window_buys_nothing(
    flight_store,
):
    google = Google(empty={X})
    serpapi, searchapi = Paid("serpapi"), Paid("searchapi")
    chained = chain(serpapi, searchapi)
    budget = RequestBudget(None)

    first = fetch(flight_store, leg((X,), MORNING), google, budget, fallbacks=chained)

    assert google.calls == [(X,)]
    assert budget.used == 1
    # The window is not sent; the answer comes back unfiltered.
    assert serpapi.calls == [(HOME, (X,), DAY, None)]
    assert searchapi.calls == []
    assert rows(first.options) == Counter({(X, 70.0): 1, (X, 71.0): 1})
    assert first.rest == ()
    assert not first.fallback_pending

    second = fetch(flight_store, leg((X,), EVENING), google, budget, fallbacks=chained)

    assert google.calls == [(X,)]
    assert budget.used == 1
    assert len(serpapi.calls) == 1
    assert rows(second.options) == rows(first.options)
    assert chained.requested == Counter({"serpapi": 1})


def test_an_unreadable_paid_entry_is_bought_again(flight_store, tmp_path):
    store_paid(flight_store, X, "serpapi")
    corrupt_payloads(tmp_path, where="q.provider = 'serpapi'")
    serpapi, searchapi = Paid("serpapi"), Paid("searchapi")

    resolution = fetch(
        flight_store,
        leg((X,), MORNING),
        Google(empty={X}),
        fallbacks=chain(serpapi, searchapi),
    )

    assert serpapi.calls == [(HOME, (X,), DAY, None)]
    assert searchapi.calls == []
    assert rows(resolution.options) == Counter({(X, 70.0): 1, (X, 71.0): 1})


def test_paid_requests_charge_no_google_budget_and_run_no_request_hooks(
    flight_store,
):
    flight_store.put_leg(leg((X,), MORNING), [])
    serpapi = Paid("serpapi")
    hooks: list[str] = []

    resolution = fetch(
        flight_store,
        leg((X,), MORNING),
        Google(empty={X}),
        RequestBudget(0),
        fallbacks=chain(serpapi),
        before_acquire=lambda: hooks.append("acquire"),
        before_request=lambda: hooks.append("request"),
    )

    assert len(serpapi.calls) == 1
    assert hooks == []
    assert rows(resolution.options) == Counter({(X, 70.0): 1, (X, 71.0): 1})


@pytest.mark.parametrize(
    "serpapi_answer",
    [
        ProviderError("SerpApi answered HTTP 429", status_code=429, kind="status"),
        ProviderError(
            "SerpApi answered in USD, not in EUR", status_code=None, kind="currency"
        ),
        TimeoutError("timed out"),
    ],
    ids=["http-429", "other-currency", "timeout"],
)
def test_a_failing_provider_is_logged_not_stored_and_asked_again_next_run(
    flight_store, tmp_path, caplog, serpapi_answer
):
    flight_store.put_leg(leg((X,), MORNING), [])
    google = Google(empty={X})
    serpapi = Paid("serpapi", serpapi_answer)
    searchapi = Paid("searchapi", "empty")

    with caplog.at_level(logging.DEBUG):
        resolution = fetch(
            flight_store,
            leg((X,), MORNING),
            google,
            fallbacks=chain(serpapi, searchapi),
        )

    assert len(serpapi.calls) == 1
    assert len(searchapi.calls) == 1
    assert list(resolution.options) == []
    assert [provider for provider, *_ in paid_fetch_rows(tmp_path)] == ["searchapi"]
    assert any(record.levelno >= logging.WARNING for record in caplog.records)

    # The next run asks SerpApi again; SearchApi answered empty already.
    fetch(
        flight_store,
        leg((X,), MORNING),
        google,
        fallbacks=chain(serpapi, searchapi),
    )

    assert len(serpapi.calls) == 2
    assert len(searchapi.calls) == 1
    assert google.calls == []


def test_an_empty_answer_is_stored_as_asked_and_the_next_provider_is_asked(
    flight_store, tmp_path
):
    flight_store.put_leg(leg((X,), MORNING), [])
    serpapi, searchapi = Paid("serpapi", "empty"), Paid("searchapi")

    resolution = fetch(
        flight_store,
        leg((X,), MORNING),
        Google(empty={X}),
        fallbacks=chain(serpapi, searchapi),
    )

    assert rows(resolution.options) == Counter({(X, 75.0): 1, (X, 76.0): 1})
    assert [(p, n) for p, _d, _r, n in paid_fetch_rows(tmp_path)] == [
        ("serpapi", 0),
        ("searchapi", 2),
    ]

    # Both were asked: the next run asks neither and has nothing pending.
    again = fetch(
        flight_store,
        leg((X,), EVENING),
        Google(empty={X}),
        fallbacks=chain(serpapi, searchapi),
    )

    assert len(serpapi.calls) == 1
    assert len(searchapi.calls) == 1
    assert rows(again.options) == rows(resolution.options)
    assert not again.fallback_pending


def test_flights_outside_the_window_end_the_chain(flight_store):
    serpapi, searchapi = Paid("serpapi"), Paid("searchapi")

    # SerpApi's flights leave at 08:00 and 19:00; neither leaves inside the
    # window 20-22. The chain does not filter.
    resolution = fetch(
        flight_store,
        leg((X,), HourBounds(earliest_departure=20, latest_departure=22)),
        Google(empty={X}),
        fallbacks=chain(serpapi, searchapi),
    )

    assert len(serpapi.calls) == 1
    assert searchapi.calls == []
    assert rows(resolution.options) == Counter({(X, 70.0): 1, (X, 71.0): 1})


def test_a_cancel_during_a_paid_request_asks_no_further_provider(flight_store):
    flight_store.put_leg(leg((X,), MORNING), [])
    cancel = threading.Event()
    serpapi = Paid("serpapi", "empty", on_call=cancel.set)
    searchapi = Paid("searchapi")

    with pytest.raises(SearchCancelled):
        fetch(
            flight_store,
            leg((X,), MORNING),
            Google(empty={X}),
            fallbacks=chain(serpapi, searchapi),
            cancel=cancel,
        )

    assert len(serpapi.calls) == 1
    assert searchapi.calls == []


class _AnnouncedLock:
    """The lock of one single identity; counts the threads that ask for it
    and sets ``second`` when the second one does, right before it waits."""

    def __init__(self, entry, asked: list[int], second: threading.Event):
        # Holds the entry: the weak dictionary keeps it only while it is used.
        self._entry = entry
        self._asked = asked
        self._second = second
        self.lock = self

    def __enter__(self):
        self._asked.append(1)
        if len(self._asked) == 2:
            self._second.set()
        self._entry.lock.acquire()

    def __exit__(self, *_exc):
        self._entry.lock.release()


def test_two_threads_on_the_same_single_buy_it_once(flight_store, monkeypatch):
    flight_store.put_leg(leg((X,), MORNING), [])
    entered, release = threading.Event(), threading.Event()
    asked: list[int] = []
    second_waits = threading.Event()
    single_lock = fallback_chain._single_lock  # noqa: SLF001 - wraps the private lock of fallback_chain
    monkeypatch.setattr(
        fallback_chain,
        "_single_lock",
        lambda query: _AnnouncedLock(single_lock(query), asked, second_waits),
    )

    def hold():
        entered.set()
        assert release.wait(5)

    serpapi = Paid("serpapi", on_call=hold)
    chained = chain(serpapi)
    results = []

    def run():
        results.append(
            fetch(
                flight_store,
                leg((X,), MORNING),
                Google(empty={X}),
                fallbacks=chained,
            )
        )

    first = threading.Thread(target=run)
    first.start()
    assert entered.wait(5)
    second = threading.Thread(target=run)
    second.start()
    # The second thread waits for the lock of the same single identity.
    assert second_waits.wait(5)
    release.set()
    first.join(5)
    second.join(5)

    assert len(serpapi.calls) == 1
    assert len(results) == 2
    assert rows(results[0].options) == rows(results[1].options)


# --- The limit per run and the open fallback ---------------------------------


def test_the_limit_skips_further_requests_counts_them_and_warns(flight_store, caplog):
    serpapi = Paid("serpapi")
    chained = chain(serpapi, max_requests=2)
    google = Google(empty={X, Y, Z})

    with caplog.at_level(logging.DEBUG):
        resolutions = [
            fetch(flight_store, leg((code,), MORNING), google, fallbacks=chained)
            for code in (X, Y, Z)
        ]

    assert [destinations for _o, destinations, _d, _r in serpapi.calls] == [
        (X,),
        (Y,),
    ]
    assert chained.requested == Counter({"serpapi": 2})
    assert chained.skipped == Counter({"serpapi": 1})
    assert [r.fallback_pending for r in resolutions] == [False, False, True]
    assert list(resolutions[2].options) == []
    assert any(record.levelno == logging.WARNING for record in caplog.records)


def test_a_provider_at_its_limit_is_skipped_and_the_next_one_is_asked(
    flight_store,
):
    serpapi, searchapi = Paid("serpapi"), Paid("searchapi")
    chained = Fallbacks(
        providers=(
            FallbackProvider(name="serpapi", transport=serpapi, max_requests=0),
            FallbackProvider(name="searchapi", transport=searchapi, max_requests=1),
        )
    )

    resolution = fetch(
        flight_store, leg((X,), MORNING), Google(empty={X}), fallbacks=chained
    )

    assert serpapi.calls == []
    assert len(searchapi.calls) == 1
    assert rows(resolution.options) == Counter({(X, 75.0): 1, (X, 76.0): 1})
    assert chained.skipped == Counter({"serpapi": 1})
    assert chained.requested == Counter({"searchapi": 1})
    # SearchApi answered with flights, so nothing is left open.
    assert not resolution.fallback_pending


def test_an_open_fallback_is_no_answer_of_the_lookup_until_a_run_buys_it(
    flight_store,
):
    google = Google(empty={X})
    single = leg((X,), MORNING)
    serpapi = Paid("serpapi")

    # A run without a key asks Google only.
    fetch(flight_store, single, google)
    assert leg_options.cached_leg_options(single, flight_store) == []

    # With an active provider at its limit, the airport stays open.
    spent = chain(serpapi, max_requests=0)
    skipped = fetch(flight_store, single, google, fallbacks=spent)
    assert skipped.fallback_pending
    assert leg_options.resolve(single, flight_store, spent).fallback_pending
    assert leg_options.cached_leg_options(single, flight_store, spent) is None

    # A later run with free requests buys it without asking Google again.
    bought = fetch(flight_store, single, google, fallbacks=chain(serpapi))
    assert google.calls == [(X,)]
    assert len(serpapi.calls) == 1
    assert not bought.fallback_pending
    assert rows(
        leg_options.cached_leg_options(single, flight_store, chain(serpapi))
    ) == Counter({(X, 70.0): 1, (X, 71.0): 1})


# --- Reading paid entries in every fetch, buying only where allowed ----------


@pytest.mark.parametrize(
    "entries, active, expected",
    [
        ({"fli": "rows", "serpapi": "rows"}, ("serpapi",), {100.0}),
        (
            {"fli": "empty", "serpapi": "rows", "searchapi": "rows"},
            ("serpapi", "searchapi"),
            {70.0, 71.0},
        ),
        (
            {"fli": "empty", "serpapi": "empty", "searchapi": "rows"},
            ("serpapi", "searchapi"),
            {75.0, 76.0},
        ),
        ({"serpapi": "rows", "fli": "empty"}, ("serpapi",), {70.0, 71.0}),
        ({"fli": "empty", "serpapi": "rows"}, ("searchapi",), {70.0, 71.0}),
        ({"fli": "empty", "searchapi": "rows", "serpapi": "rows"}, (), {70.0, 71.0}),
        ({"serpapi": "rows"}, (), {70.0, 71.0}),
        ({"searchapi": "rows"}, ("serpapi",), {75.0, 76.0}),
    ],
    ids=[
        "fli-first",
        "serpapi-before-searchapi",
        "searchapi-after-empty-serpapi",
        "paid-before-a-newer-empty-fli",
        "inactive-provider-read",
        "chain-order-without-fallbacks",
        "paid-alone-without-fallbacks",
        "inactive-paid-alone",
    ],
)
def test_each_destination_takes_the_first_non_empty_entry_of_fli_then_every_paid_provider(
    flight_store, clock, entries, active, expected
):
    # Stored in the order given, each a minute after the one before.
    for provider, answer in entries.items():
        clock.now += timedelta(minutes=1)
        if provider == "fli":
            options = [] if answer == "empty" else [row(X, FLI_PRICE)]
            flight_store.put_leg(leg((X,), MORNING), options)
        else:
            store_paid(flight_store, X, provider, empty=answer == "empty")
    paid = [Paid(name) for name in active]
    chained = chain(*paid) if active else None
    single = leg((X,), MORNING)
    google = Google()

    # The estimate needs no fallbacks; lookup and run get the active ones.
    estimate = leg_options.plan_leg(single, flight_store)
    lookup = leg_options.resolve(single, flight_store, chained)
    run = fetch(flight_store, single, google, fallbacks=chained)

    assert estimate.rest == ()
    assert {option.price for option in lookup.options} == expected
    assert lookup.rest == ()
    assert {option.price for option in run.options} == expected
    assert google.calls == []
    assert all(provider.calls == [] for provider in paid)


@pytest.mark.parametrize("cached_rest", [False, True], ids=["cold", "rest-cached"])
@pytest.mark.parametrize(
    "providers", [("serpapi",), ("searchapi",), ()], ids=["active", "other", "none"]
)
def test_a_batch_reads_every_stored_paid_answer_and_estimates_alike(
    flight_store, providers, cached_rest
):
    # X: Google answered empty in the morning, SerpApi bought flights. The
    # batch asks in the evening, so only the paid entry knows X, whichever
    # provider is active now.
    flight_store.put_leg(leg((X,), MORNING), [])
    store_paid(flight_store, X, "serpapi")
    if cached_rest:
        flight_store.put_leg(leg((Y,), EVENING), [row(Y, 90.0)])
    paid = [Paid(name) for name in providers]
    chained = chain(*paid) if providers else None
    google = Google()
    batch = leg((X, Y), EVENING)

    missing = leg_options.plan_leg(batch, flight_store).rest
    resolution = fetch(flight_store, batch, google, fallbacks=read_only(chained))

    asked = [code for call in google.calls for code in call]
    # The estimate names the destinations the run asks Google for.
    assert list(missing) == asked
    assert all(provider.calls == [] for provider in paid)
    assert asked == ([] if cached_rest else [Y])
    assert {(X, 70.0), (X, 71.0)} <= set(rows(resolution.options))


@pytest.mark.parametrize(
    "prepare, query_, google_empty",
    [
        # A rest of one destination from a batch asks Google only.
        (lambda s: s.put_leg(leg((X,), MORNING), [row(X, FLI_PRICE)]), (X, Y), {Y}),
        # A city with two airports answered empty: no purchase.
        (lambda s: None, (X, Y), {X, Y}),
        # A batch whose answer lacks X.
        (lambda s: None, (X, Y, Z), {X}),
    ],
    ids=["batch-rest-of-one", "city-with-two-airports", "batch-lacking-x"],
)
def test_a_fetch_of_several_destinations_never_buys(
    flight_store, prepare, query_, google_empty
):
    prepare(flight_store)
    serpapi = Paid("serpapi")
    chained = chain(serpapi)

    resolution = fetch(
        flight_store,
        leg(query_, MORNING),
        Google(empty=google_empty),
        fallbacks=chained,
    )

    assert serpapi.calls == []
    assert chained.requested == Counter()
    assert not resolution.fallback_pending


def test_a_single_fetch_not_allowed_to_buy_asks_no_provider(flight_store):
    serpapi = Paid("serpapi")
    chained = chain(serpapi)

    resolution = fetch(
        flight_store,
        leg((X,), MORNING),
        Google(empty={X}),
        fallbacks=read_only(chained),
    )

    assert serpapi.calls == []
    assert list(resolution.options) == []
    assert chained.requested == Counter()


@pytest.mark.parametrize(
    ("status", "stops"),
    [(401, True), (403, True), (429, True), (500, False)],
    ids=["http-401", "http-403", "http-429", "http-500"],
)
def test_a_rejected_key_or_spent_account_ends_the_provider_for_the_job(
    flight_store, caplog, status, stops
):
    failure = ProviderError(
        f"SerpApi failed: HTTP {status}", status_code=status, kind="status"
    )
    serpapi, searchapi = Paid("serpapi", failure), Paid("searchapi")
    chained = chain(serpapi, searchapi)
    google = Google(empty={X, Y})

    with caplog.at_level(logging.WARNING):
        for code in (X, Y):
            resolution = fetch(
                flight_store, leg((code,), MORNING), google, fallbacks=chained
            )
            # The next provider is still asked.
            assert rows(resolution.options) == Counter(
                {(code, 75.0): 1, (code, 76.0): 1}
            )

    assert len(serpapi.calls) == (1 if stops else 2)
    assert len(searchapi.calls) == 2
    ended = [r for r in caplog.records if "asked no more" in r.getMessage()]
    assert len(ended) == (1 if stops else 0)
    # A new job asks the provider again.
    fetch(
        flight_store,
        leg((Z,), MORNING),
        Google(empty={Z}),
        fallbacks=chain(serpapi, searchapi),
    )
    assert len(serpapi.calls) == (2 if stops else 3)
