"""Search results and provider answers the browser tests share."""

from __future__ import annotations

from datetime import datetime, time

from fake_flights import fake_option


def matrix_detail_results(
    origins, destinations, travel_date, _restrictions, _settings, *, return_date=None
):
    if return_date is not None:
        return []
    rows = []
    when = datetime.combine(travel_date, time(10))
    for origin in origins:
        for destination in destinations:
            outbound = origin in {"FRA", "STR"}
            broad = len(destinations if outbound else origins) > 1
            city_airport = destination if outbound else origin
            if not outbound and city_airport == "BCN" and travel_date.weekday() == 6:
                continue
            if city_airport != "LIS":
                price = 400
            elif outbound and broad:
                price = 40 if origin == "FRA" else 60
            elif outbound:
                price = 100 if origin == "FRA" else 130
            elif not broad:
                price = 80
            else:
                price = 10 if travel_date.weekday() == 5 else 22
            rows.append(fake_option(origin, destination, price, when, 0))
    return rows
