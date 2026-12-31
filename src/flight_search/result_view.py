"""Browser result projections and price matrices, independent of Flask."""

from collections import defaultdict
from datetime import date, timedelta

from flight_search.airports import CityGroup, build_city_groups
from flight_search.combine import StaleCheck, never_stale
from flight_search.coverage import CacheCoverage, cell_state
from flight_search.dates import DatePair
from flight_search.oneway import OnewayPlan, OnewayResult
from flight_search.search import SearchResult
from flight_search.web_results import ConfirmedPair, oneway_results


def _date_axis(start: date, end: date) -> tuple[date, ...]:
    return tuple(start + timedelta(days=i) for i in range((end - start).days + 1))


def _city_entry(
    city: CityGroup, *, best: dict | None, rank: int, rows: list[dict]
) -> dict:
    """A destination of the result list, also one without a listed row."""
    return {
        "key": city.key,
        "name": city.display,
        "country": city.country,
        "best": best,
        "rank": rank,
        "rows": rows,
    }


def build_oneway_view(
    result: OnewayResult,
    *,
    plan: OnewayPlan,
    per_city: int,
    stale: StaleCheck = never_stale,
    coverage: CacheCoverage | None = None,
) -> dict:
    """Combine the one-way list with prices and coverage by origin and day.

    The run stamps ``mode``, ``revision`` and ``query`` on the result.
    """
    axis = _date_axis(plan.start, plan.end)
    allowed = frozenset(plan.days)
    destinations = build_city_groups(plan.destinations)
    failed = {
        (failure.day, code) for failure in result.failures for code in failure.codes
    }
    failed_cells = {
        (city.key, day)
        for city in destinations
        for day in allowed
        if any((day, code) in failed for code in city.codes)
    }

    prices: dict[tuple[str, str, date], float] = {}
    for city in result.cities:
        for flight in city.flights:
            key = (flight.option.origin, city.city.key, flight.day)
            price = round(flight.option.price, 2)
            prices[key] = min(prices.get(key, price), price)

    matrix = {}
    for origin in plan.origins:
        rows = {}
        for city in destinations:
            cells = []
            for day in axis:
                price = prices.get((origin, city.key, day))
                state = cell_state(
                    allowed=day in allowed,
                    price=price,
                    failed=(city.key, day) in failed_cells,
                    missing=coverage is not None
                    and any(coverage.missing(code, day, "out") for code in city.codes),
                )
                cells.append([state, price] if state == "found" else [state])
            rows[city.key] = cells
        matrix[origin] = rows

    view = oneway_results(result, plan.settings, stale)
    visible_cities = {city["key"] for city in view["cities"]}
    for city in destinations:
        if city.key not in visible_cities:
            view["cities"].append(
                _city_entry(city, best=None, rank=len(view["options"]), rows=[])
            )
    return {
        **view,
        "v": 1,
        "currency": plan.settings.currency,
        "adults": plan.settings.adults,
        "per_city": per_city,
        "origins": list(plan.origins),
        "axis": {"depart": [day.isoformat() for day in axis]},
        "matrix": matrix,
    }


def _overview(row: dict[int, tuple]) -> tuple:
    """The best priced cell of one outbound day, checked before estimated.

    It names its return column and the columns of the other priced return
    days; their states and prices stand once in the pair cells.
    """
    priced = sorted(
        (column for column, cell in row.items() if len(cell) == 2),
        key=lambda column: (row[column][0] != "found", row[column][1], column),
    )
    if priced:
        best, *alternatives = priced
        return (*row[best], {"return": best, "alternatives": alternatives})
    if any(cell[0] == "failed" for cell in row.values()):
        return ("failed",)
    return ("uncached",) if row else ("empty",)


def build_roundtrip_matrix(
    result: SearchResult,
    confirmed_pairs: list[ConfirmedPair],
    *,
    start: date,
    end: date,
    coverage: CacheCoverage | None = None,
) -> dict:
    """Project checked and discovery prices per actual outbound airport."""
    request = result.request
    destinations = build_city_groups(request.destinations)
    days = _date_axis(start, end)
    iso_days = [day.isoformat() for day in days]
    checked = {(candidate.city.key, candidate.pair) for candidate in result.shortlist}
    discovery = result.discovery
    outbound_prices = discovery.outbound_prices if discovery else {}
    screens = discovery.screens if discovery else {}
    failures = discovery.failed if discovery else set()

    confirmed: dict[tuple[str, str, date, date], float] = {}
    rows_by_city: dict[str, list[dict]] = defaultdict(list)
    for row in confirmed_pairs:
        pair = row.itinerary
        if pair.out.legs:
            key = (pair.out.origin, pair.city_key, pair.depart_date, pair.return_date)
            total = round(pair.total, 2)
            confirmed[key] = min(confirmed.get(key, total), total)
        rows_by_city[pair.city_key].append(
            {"id": row.id, "keys": row.keys, "rank": row.rank}
        )

    def city_prices(city):
        inbound = {}
        for code in city.codes:
            if screen := screens.get(code):
                for day, price in screen.ret.items():
                    inbound[day] = min(inbound.get(day, price), price)
        failed = {
            (day, direction)
            for code in city.codes
            for day in days
            for direction in ("out", "ret")
            if (code, day, direction) in failures
        }
        missing = {
            (day, direction)
            for code in city.codes
            for day in days
            for direction in ("out", "ret")
            if coverage is not None and coverage.missing(code, day, direction)
        }
        return inbound, failed, missing

    city_data = {city.key: city_prices(city) for city in destinations}
    matrix = {}
    excluded = ("excluded",)
    date_columns = {day: index for index, day in enumerate(days)}
    # Return columns per outbound day, once, and sparse city rows: a full
    # day-by-day matrix per city and origin grows large over long ranges.
    return_columns: list[list[int]] = [[] for _ in days]
    for pair in request.pairs:
        return_columns[date_columns[pair.depart]].append(date_columns[pair.ret])

    for origin in request.origins:
        overview, pairs = {}, {}
        for city in destinations:
            inbound, failed, missing = city_data[city.key]
            grid = []
            summary = []
            for index, departure in enumerate(days):
                columns = return_columns[index]
                if not columns:
                    grid.append({})
                    summary.append(excluded)
                    continue
                row = {}
                outbound = min(
                    (
                        outbound_prices[(origin, code, departure)]
                        for code in city.codes
                        if (origin, code, departure) in outbound_prices
                    ),
                    default=None,
                )
                for column in columns:
                    arrival = days[column]
                    iso_arrival = iso_days[column]
                    price = confirmed.get((origin, city.key, departure, arrival))
                    back = inbound.get(iso_arrival)
                    estimate = (
                        round(outbound + back, 2)
                        if outbound is not None
                        and back is not None
                        and (city.key, DatePair(departure, arrival)) not in checked
                        else None
                    )
                    state = cell_state(
                        allowed=True,
                        price=price,
                        estimate=estimate,
                        failed=(departure, "out") in failed
                        or (arrival, "ret") in failed,
                        missing=(departure, "out") in missing
                        or (arrival, "ret") in missing,
                    )
                    amount = price if price is not None else estimate
                    if state != "empty":
                        row[column] = (
                            (state, amount) if amount is not None else (state,)
                        )
                grid.append(row)
                summary.append(_overview(row))
            overview[city.key] = summary
            pairs[city.key] = grid
        matrix[origin] = {"overview": overview, "pairs": pairs}

    cities = []
    for city in destinations:
        rows = rows_by_city[city.key]
        best = rows[0] if rows else None
        cities.append(
            _city_entry(
                city,
                best=best["keys"] if best else None,
                rank=best["rank"] if best else len(confirmed_pairs),
                rows=rows,
            )
        )
    priced = any(
        len(cell) > 1
        for by_origin in matrix.values()
        for cells in by_origin["overview"].values()
        for cell in cells
    )
    return {
        "v": 1,
        "priced": priced,
        "origins": request.origins,
        "axis": {"depart": iso_days, "ret": iso_days, "return_columns": return_columns},
        "cities": cities,
        "matrix": matrix,
    }
