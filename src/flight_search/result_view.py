"""Browser result projections and price matrices, independent of Flask."""

from datetime import date, timedelta

from flight_search.airports import CityGroup, build_city_groups
from flight_search.coverage import cell_state
from flight_search.oneway import OnewayPlan, OnewayResult
from flight_search.web_results import oneway_results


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
) -> dict:
    """Combine the one-way list with prices and coverage by origin and day.

    The run stamps ``type``, ``revision`` and ``query`` on the result.
    """
    start, end = plan.start, plan.end
    axis = tuple(start + timedelta(days=i) for i in range((end - start).days + 1))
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
                )
                cells.append([state, price] if state == "found" else [state])
            rows[city.key] = cells
        matrix[origin] = rows

    view = oneway_results(result, plan.settings)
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
        "per_city": per_city,
        "origins": list(plan.origins),
        "axis": {"depart": [day.isoformat() for day in axis]},
        "matrix": matrix,
    }
