"""Fetch the stale prices of a finished browser search again.

A job is planned against the shown result and fetches without holding any
lock, on a store that reads nothing older than the age at which a price counts
as stale. Its queries are those of the search, so every later search reads
their answers. The merge then builds the refreshed days from the cache with
the functions of the next search and puts only them into the result.

``PriceMarks`` remembers what the user saw first, for the old price beside a
changed one and the placeholder of one that is gone.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date
from threading import Event

from flight_search.airports import CityGroup
from flight_search.combine import FlightOption, StaleCheck
from flight_search.deep_search import find_city
from flight_search.detail import OptionKey
from flight_search.fallbacks import Fallbacks, read_only
from flight_search.fli_api import RequestBudget
from flight_search.leg_options import (
    Direction,
    SearchCancelled,
    cached_leg_options,
    fetch_leg_options,
    plan_leg,
    trip_destination,
)
from flight_search.oneway import (
    FailureTally,
    OnewayFailure,
    OnewayPlan,
    OnewayResult,
    city_from_cache,
    fetch_oneway,
    leg_query,
    record_fetch,
    replace_city_flights,
)
from flight_search.roundtrip import RoundtripPlan
from flight_search.search import SearchResult, add_confirmed
from flight_search.store import FlightStore, LegQuery
from flight_search.web_results import (
    cheapest_return,
    combination_id,
    oneway_results,
    project_outbound_choices,
)

Plan = RoundtripPlan | OnewayPlan
Result = SearchResult | OnewayResult
Queries = Mapping[LegQuery, bool]
"""The queries of a job in the order they go out, each with whether it may buy
from the paid fallbacks (ADR 0018)."""


class RefreshError(ValueError):
    """A refresh with an unknown scope or without the ids of its card."""


class UnknownCard(ValueError):
    """The ids name no card of the shown result."""


# --- What the user sees ------------------------------------------------------


@dataclass(frozen=True, slots=True)
class PriceLine:
    """What counts as one price: a one-way flight, or a date pair of a round
    trip by its cheapest combination."""

    id: str
    city: str
    row: str
    """The id of the priced row whose price the line shows (``_priced_rows``)."""
    price: float
    stale: tuple[OptionKey, ...]
    """The (city, day, direction) of its stale flights."""
    placeholder: dict
    """What the browser shows in its place once it is gone."""


def _priced_rows(payload: dict) -> Iterator[tuple[str, dict]]:
    """Each row of a result payload that shows a price, by its id.

    One-way these are the flights; for a round trip each combination and each
    outbound flight, which carries the price of its cheapest trip.
    """
    choices = payload.get("outbound_choices")
    if choices is None:
        for city in payload["cities"]:
            for row in city["rows"]:
                yield row["id"], row
        return
    for outbound_id, entries in choices["returns_by_outbound"].items():
        for entry in entries:
            yield combination_id(outbound_id, entry["id"]), entry
        if entries:
            yield outbound_id, choices["options"][outbound_id]


def _price_lines(payload: dict) -> list[PriceLine]:
    if "outbound_choices" in payload:
        return _date_pairs(payload["outbound_choices"])
    lines = []
    for city in payload["cities"]:
        for row in city["rows"]:
            flight = payload["options"][row["id"]]
            key: OptionKey = (city["key"], date.fromisoformat(row["date"]), "out")
            lines.append(
                PriceLine(
                    id=row["id"],
                    city=city["key"],
                    row=row["id"],
                    price=row["keys"]["price"],
                    stale=(key,) if flight["stale"] else (),
                    placeholder={
                        "id": row["id"],
                        "date": row["date"],
                        "flight": flight,
                    },
                )
            )
    return lines


def _date_pair_id(group: dict, entry: dict) -> str:
    """The id of the date pair of an outbound group and a return entry, like
    that of its card in the browser (view-model.js)."""
    return f"{group['city_key']}|{group['date']}|{entry['date']}"


def _date_pairs(choices: dict) -> list[PriceLine]:
    trips: dict[str, tuple[dict, list[tuple[str, dict]]]] = {}
    for group in choices["outbound_groups"]:
        for outbound_id in group["options"]:
            for entry in choices["returns_by_outbound"][outbound_id]:
                _, combinations = trips.setdefault(
                    _date_pair_id(group, entry), (group, [])
                )
                combinations.append((outbound_id, entry))
    options = choices["options"]
    lines = []
    for line_id, (group, combinations) in trips.items():
        city, depart, ret = group["city_key"], group["date"], combinations[0][1]["date"]
        outbound_id, cheapest = min(combinations, key=lambda c: c[1]["keys"]["price"])
        stale: list[OptionKey] = []
        if any(options[outbound]["stale"] for outbound, _ in combinations):
            stale.append((city, date.fromisoformat(depart), "out"))
        if any(options[entry["id"]]["stale"] for _, entry in combinations):
            stale.append((city, date.fromisoformat(ret), "ret"))
        lines.append(
            PriceLine(
                id=line_id,
                city=city,
                row=combination_id(outbound_id, cheapest["id"]),
                price=cheapest["keys"]["price"],
                stale=tuple(stale),
                placeholder={"id": line_id, "depart": depart, "return": ret},
            )
        )
    return lines


def _card_line(payload: dict, ids: Sequence[str]) -> PriceLine | None:
    """The price line of the card with these ids, or None without such a card.

    One id names a one-way flight, a combination or an outbound flight, whose
    price is that of its cheapest trip; two name an outbound and a return.
    """
    if "outbound_choices" in payload:
        line_id = _date_pair_of(payload["outbound_choices"], tuple(ids))
    else:
        line_id = ids[0] if len(ids) == 1 else None
    return next((line for line in _price_lines(payload) if line.id == line_id), None)


def _date_pair_of(choices: dict, ids: tuple[str, ...]) -> str | None:
    for group in choices["outbound_groups"]:
        for outbound_id in group["options"]:
            entries = choices["returns_by_outbound"][outbound_id]
            cheapest = cheapest_return(entries)
            if cheapest and ids == (outbound_id,):
                return _date_pair_id(group, cheapest)
            for entry in entries:
                pair = (outbound_id, entry["id"])
                if ids in (pair, (combination_id(*pair),)):
                    return _date_pair_id(group, entry)
    return None


def _shown(
    result: Result, plan: Plan, cities: Sequence[CityGroup], stale: StaleCheck
) -> dict:
    """The part of the browser's payload that lists the prices of ``cities``."""
    keys = {city.key for city in cities}
    if isinstance(result, OnewayResult):
        assert isinstance(plan, OnewayPlan)  # a one-way plan gives one-way results
        own = tuple(entry for entry in result.cities if entry.city.key in keys)
        return oneway_results(replace(result, cities=own), plan.settings, stale)
    shortlist = tuple(c for c in result.shortlist if c.city.key in keys)
    choices = project_outbound_choices(replace(result, shortlist=shortlist), stale)
    return {"outbound_choices": choices.payload()}


@dataclass(frozen=True, slots=True)
class PriceMarks:
    """The first shown price of each row in a refreshed city, and the lines a
    refresh removed; a run keeps them until the next search."""

    first: Mapping[str, float] = field(default_factory=dict)
    gone: Mapping[str, PriceLine] = field(default_factory=dict)

    def after(self, before: dict, now: dict) -> PriceMarks:
        """The marks once the payload part ``before`` became ``now``."""
        prices = {row_id: row["keys"]["price"] for row_id, row in _priced_rows(before)}
        left = {line.id for line in _price_lines(now)}
        gone = {line.id: line for line in _price_lines(before) if line.id not in left}
        return PriceMarks({**prices, **self.first}, {**self.gone, **gone})

    def annotate(self, payload: dict) -> None:
        """Add ``was`` to each changed price and ``gone`` to each city.

        A line shown again, also by a deep search, needs no placeholder.
        """
        for row_id, row in _priced_rows(payload):
            price = row["keys"]["price"]
            if self.first.get(row_id, price) != price:
                row["was"] = self.first[row_id]
        shown = {line.id for line in _price_lines(payload)}
        for city in payload["cities"]:
            city["gone"] = [
                {**line.placeholder, "was": self.first[line.row]}
                for line in self.gone.values()
                if line.city == city["key"] and line.id not in shown
            ]


# --- The job -----------------------------------------------------------------


@dataclass(slots=True)
class Fetched:
    """What a job asked, in order, and why it ended early, if it did."""

    outcomes: dict[LegQuery, OnewayFailure | None] = field(default_factory=dict)
    """Each query that was answered, or one-way failed."""
    requests: int = 0
    error: Exception | None = None
    cancelled: bool = False


@dataclass(frozen=True, slots=True)
class PriceChanges:
    """How many stale prices a refresh fetched anew and how they changed.

    A price counts once every query behind its stale flights was answered.
    """

    prices: int = 0
    cheaper: int = 0
    dearer: int = 0
    gone: int = 0


@dataclass(frozen=True, slots=True)
class RefreshJob:
    plan: Plan
    scope: str
    """``city``, or ``card`` for one price of it."""
    cities: tuple[CityGroup, ...]
    """The cities with a stale price; the merge touches no other."""
    lines: tuple[PriceLine, ...]
    """The stale prices as shown before the job."""
    queries: Queries
    requests: int
    """The queries Google has to answer; paid requests may follow."""
    stale: StaleCheck

    def run(
        self,
        *,
        cache: FlightStore,
        budget: RequestBudget,
        fallbacks: Fallbacks | None,
        cancel: Event,
        progress: Callable[[int], None],
    ) -> Fetched:
        """Send the queries one after the other; the answers go to ``cache``.

        Never raises for a failed fetch, as what came before it is kept
        (ADR 0009). It ends a round trip; one-way each day stands alone, so
        the job goes on until a search would stop asking (``FailureTally``).
        ``progress`` receives the number of Google requests sent.
        """
        fetched = Fetched()
        tally = FailureTally()
        for query, may_buy in self.queries.items():
            buyers = fallbacks if may_buy else read_only(fallbacks)
            failure = None
            try:
                if isinstance(self.plan, OnewayPlan):
                    outcome = fetch_oneway(
                        self.plan,
                        query.day,
                        query.trip_destinations,
                        cache=cache,
                        budget=budget,
                        fallbacks=buyers,
                        cancel=cancel,
                    )
                    if outcome.skipped:
                        fetched.cancelled = True
                        break
                    tally.add(outcome)
                    failure = outcome.failure
                else:
                    fetch_leg_options(
                        query,
                        store=cache,
                        budget=budget,
                        fallbacks=buyers,
                        cancel=cancel,
                    )
            except SearchCancelled:
                fetched.cancelled = True
                break
            except Exception as exc:  # noqa: BLE001 - the caller logs and shows it
                fetched.error = exc
                break
            finally:
                progress(budget.used)
            fetched.outcomes[query] = failure
            if tally.aborted.is_set():
                break
        fetched.requests = budget.used
        fetched.error = fetched.error or tally.error(len(self.queries))
        return fetched

    def merge(
        self,
        current: Result,
        fetched: Fetched,
        marks: PriceMarks,
        *,
        cache: FlightStore,
        fallbacks: Fallbacks | None,
    ) -> tuple[Result, PriceMarks, PriceChanges]:
        """Put the refreshed days into ``current``, read back from ``cache``.

        ``cache`` reads with the lifetime of a search and ``fallbacks`` names
        its active providers, so the next search builds the same. A query
        that failed, was not sent or whose purchase is still open keeps the
        shown flights of its airports; an empty answer replaces them.
        """
        found: dict[LegQuery, list[FlightOption]] = {}
        for query, failure in fetched.outcomes.items():
            buyers = fallbacks if self.queries[query] else None
            options = cached_leg_options(query, cache, buyers)
            if failure is None and options is not None:
                found[query] = options
        if isinstance(current, OnewayResult):
            merged = self._merge_oneway(current, fetched, found, cache, fallbacks)
        else:
            merged = self._merge_roundtrip(current, found)
        before = _shown(current, self.plan, self.cities, self.stale)
        now = _shown(merged, self.plan, self.cities, self.stale)
        return merged, marks.after(before, now), self._changes(found, now)

    def _merge_roundtrip(
        self, current: SearchResult, found: Mapping[LegQuery, list[FlightOption]]
    ) -> SearchResult:
        options: dict[OptionKey, tuple[FlightOption, ...]] = {}
        for key in _stale_keys(self.lines):
            queries = self._queries_of(key)
            renewed = {
                code
                for query in queries
                if query in found
                for code in query.trip_destinations
            }
            options[key] = (
                *(
                    option
                    for option in current.options[key]
                    if trip_destination(option, key[2]) not in renewed
                ),
                *(option for query in queries for option in found.get(query, ())),
            )
        return add_confirmed(current, (), options)

    def _merge_oneway(
        self,
        current: OnewayResult,
        fetched: Fetched,
        found: Collection[LegQuery],
        cache: FlightStore,
        fallbacks: Fallbacks | None,
    ) -> OnewayResult:
        assert isinstance(self.plan, OnewayPlan)

        def airports(answered: bool) -> set[tuple[date, str]]:
            return {
                (query.day, code)
                for query in self.queries
                if (query in found) == answered
                for code in query.trip_destinations
            }

        # Of two queries for one airport and day both must be answered, else the
        # flights only the other one shows would be lost.
        renewed = airports(answered=True) - airports(answered=False)
        for city in self.cities:
            fresh = city_from_cache(self.plan, city, cache, fallbacks)
            current = replace_city_flights(current, city, fresh, renewed)
            for query, failure in fetched.outcomes.items():
                current = record_fetch(
                    current, city, query.day, query.trip_destinations, failure
                )
        return replace(current, requests=current.requests + fetched.requests)

    def _queries_of(self, key: OptionKey) -> list[LegQuery]:
        """The queries whose answers make up the flights of a key."""
        city_key, day, direction = key
        [codes] = [city.codes for city in self.cities if city.key == city_key]
        return [
            query
            for query in self.queries
            if (query.day, query.direction) == (day, direction)
            and not set(codes).isdisjoint(query.trip_destinations)
        ]

    def _changes(self, found: Collection[LegQuery], now: dict) -> PriceChanges:
        refreshed = {
            key
            for key in _stale_keys(self.lines)
            if all(query in found for query in self._queries_of(key))
        }
        lines = [line for line in self.lines if refreshed.issuperset(line.stale)]
        prices = {line.id: line.price for line in _price_lines(now)}
        kept = [line for line in lines if line.id in prices]
        return PriceChanges(
            prices=len(lines),
            cheaper=sum(prices[line.id] < line.price for line in kept),
            dearer=sum(prices[line.id] > line.price for line in kept),
            gone=len(lines) - len(kept),
        )


def _stale_keys(lines: Sequence[PriceLine]) -> list[OptionKey]:
    """Each stale (city, day, direction) once, in the order of the lines."""
    return list(dict.fromkeys(key for line in lines for key in line.stale))


# --- Its plan ----------------------------------------------------------------


def plan_refresh(
    result: Result,
    plan: Plan,
    scope: str | None,
    *,
    city_key: str | None = None,
    ids: Sequence[str] = (),
    stale: StaleCheck,
    cache: FlightStore,
) -> RefreshJob:
    """Plan the refresh of the stale prices of a city, or for the scope
    ``card`` of the card with these ``ids``; sends no request.

    ``cache`` is the store the job will fetch with, so the plan counts the
    requests by the rule of the run (ADR 0005). Raises ``RefreshError`` for an
    unknown scope, ``deep_search.UnknownCity`` for an unknown city and
    ``UnknownCard`` for ids the result does not show.
    """
    destinations = (
        plan.destinations if isinstance(plan, OnewayPlan) else plan.request.destinations
    )
    if scope == "city":
        city = find_city(destinations, city_key or "")
        shown = _price_lines(_shown(result, plan, (city,), stale))
    elif scope == "card":
        line = _find_card(result, plan, ids, stale)
        city = find_city(destinations, line.city)
        shown = [line]
    else:
        raise RefreshError(f"Unknown refresh: {scope}.")
    lines = tuple(line for line in shown if line.stale)
    queries: dict[LegQuery, bool] = {}
    for _, day, direction in _stale_keys(lines):
        if isinstance(result, OnewayResult):
            assert isinstance(plan, OnewayPlan)
            asked = _oneway_queries(result, plan, city, day)
        else:
            asked = _roundtrip_queries(result, city, day, direction)
        for query, may_buy in asked:
            queries[query] = may_buy or queries.get(query, False)
    return RefreshJob(
        plan=plan,
        scope=scope,
        cities=(city,) if lines else (),
        lines=lines,
        queries=queries,
        requests=sum(bool(plan_leg(query, cache).rest) for query in queries),
        stale=stale,
    )


def _find_card(
    result: Result, plan: Plan, ids: Sequence[str], stale: StaleCheck
) -> PriceLine:
    listed = result.cities if isinstance(result, OnewayResult) else result.shortlist
    for city in dict.fromkeys(entry.city for entry in listed):
        line = _card_line(_shown(result, plan, (city,), stale), ids)
        if line is not None:
            return line
    raise UnknownCard("This price is no longer in the results.")


def _oneway_queries(
    result: OnewayResult, plan: OnewayPlan, city: CityGroup, day: date
) -> list[tuple[LegQuery, bool]]:
    """The whole batches of the day that hold an airport of the city, then
    each airport the search or a deep search asked alone.

    In this order, as a batch asks only for the airports the cache lacks: after
    the single ones it would ask for fewer than a search does. The single ones
    go out again because the new batch would beat their older answer
    (ADR 0017), and with it the flights only they show.
    """
    batches = [b for b in plan.batches if not set(b).isdisjoint(city.codes)]
    alone = [
        (code,)
        for code in city.codes
        if plan.may_buy((code,)) or (day, code) in result.alone
    ]
    return [
        *((leg_query(plan, day, codes), False) for codes in batches),
        *((leg_query(plan, day, codes), True) for codes in alone),
    ]


def _roundtrip_queries(
    result: SearchResult, city: CityGroup, day: date, direction: Direction
) -> list[tuple[LegQuery, bool]]:
    """Each named airport of the city alone, as discovery asks it, and the
    others together, as the confirmation does; that one may buy only for a
    city with one airport (ADR 0018)."""
    request = result.request
    window = request.depart_window if direction == "out" else request.return_window
    named = [code for code in city.codes if code in request.explicit]
    others = tuple(code for code in city.codes if code not in request.explicit)
    asked: list[tuple[tuple[str, ...], bool]] = [((code,), True) for code in named]
    if others:
        asked.append((others, len(city.codes) == 1))
    return [
        (
            LegQuery(
                request.origins,
                codes,
                day,
                direction,
                window.restrictions(),
                request.settings,
            ),
            may_buy,
        )
        for codes, may_buy in asked
    ]
