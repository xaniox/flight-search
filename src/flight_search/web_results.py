"""Project the one-way and round-trip results for the browser views."""

from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import dataclass, field
from functools import cache

from flight_search.airport_timezones import arrival_utc, departure_utc, stay_minutes
from flight_search.combine import (
    FlightOption,
    Itinerary,
    StaleCheck,
    direction_dict,
    moment_json,
    never_stale,
    older_fetch,
    option_rank,
)
from flight_search.config import SearchSettings
from flight_search.detail import OptionKey, eligible_options
from flight_search.links import attach_links, itinerary_url, leg_url
from flight_search.oneway import OnewayResult
from flight_search.search import SearchResult

logger = logging.getLogger(__name__)


def _content_id(*parts: object) -> str:
    """A short id that stays the same as long as its content does."""
    content = json.dumps(parts, default=str, separators=(",", ":"))
    return hashlib.blake2b(content.encode(), digest_size=8).hexdigest()


def _option_id(flight: FlightOption, *, outbound: bool) -> str:
    """The id of a flight from its direction and its identity.

    The price is not part of the id, so an open selection stays with its
    flight when the price changes (ADR 0010).
    """
    return _content_id("out" if outbound else "ret", *flight.identity)


def combination_id(outbound_id: str, return_id: str) -> str:
    """The id of a round trip from the ids of its two flights."""
    return _content_id(outbound_id, return_id)


def cheapest_return(entries: list[dict]) -> dict | None:
    """The return entry whose round trip gives an outbound flight its price
    and its age, or None without a compatible return."""
    return min(entries, key=lambda entry: entry["keys"]["price"], default=None)


def _compatible_instants(arrival: int | None, departure: int | None) -> bool:
    return arrival is None or departure is None or departure >= arrival


def _keys(price: float, travel: int, stops: int) -> dict:
    """The sort keys of a row the browser lists."""
    return {"price": price, "travel": travel, "stops": stops}


def _option_payload(flight: FlightOption, stale: StaleCheck) -> dict:
    """The view of a flight: its dict with the fetch time and the stale mark."""
    return {**direction_dict(flight), "stale": stale(flight.fetched_at)}


def oneway_results(
    result: OnewayResult, settings: SearchSettings, stale: StaleCheck = never_stale
) -> dict:
    """Project the city lists and share each one-way option by content ID.

    ``stale`` decides the stale mark of each option (ADR 0010).
    """
    ranked = sorted(
        (flight for city in result.cities for flight in city.flights),
        key=lambda flight: option_rank(flight.option),
    )
    ranks = {}
    options = {}
    for flight in ranked:
        option = flight.option
        flight_id = _option_id(option, outbound=True)
        ranks[flight_id] = len(options)
        options[flight_id] = {
            **_option_payload(option, stale),
            "booking_url": leg_url(option, settings),
        }

    cities: list[dict] = []
    for city in result.cities:
        rows = []
        for flight in city.flights:
            option = flight.option
            flight_id = _option_id(option, outbound=True)
            rows.append(
                {
                    "id": flight_id,
                    "date": flight.day.isoformat(),
                    "keys": _keys(
                        round(option.price, 2), option.duration, option.stops
                    ),
                    "rank": ranks[flight_id],
                }
            )
        best = rows[0]
        cities.append(
            {
                "key": city.city.key,
                "name": city.city.display,
                "country": city.city.country,
                "best": best["keys"],
                "rank": best["rank"],
                "rows": rows,
            }
        )
    return {
        "count": sum(len(city["rows"]) for city in cities),
        "options": options,
        "cities": cities,
    }


@dataclass(frozen=True, slots=True)
class ConfirmedPair:
    """A confirmed round trip with its content ID, sort keys and rank."""

    itinerary: Itinerary
    id: str
    keys: dict
    rank: int


def confirmed_pairs(
    result: SearchResult, settings: SearchSettings
) -> list[ConfirmedPair]:
    """The compatible confirmed round trips in the order of the search core."""
    outbound_arrival = cache(arrival_utc)
    inbound_departure = cache(departure_utc)

    def compatible(outbound: FlightOption, inbound: FlightOption) -> bool:
        return _compatible_instants(
            outbound_arrival(outbound), inbound_departure(inbound)
        )

    itineraries = result.itineraries(compatible=compatible)
    attach_links(itineraries, settings)
    return [
        ConfirmedPair(
            pair,
            combination_id(
                _option_id(pair.out, outbound=True),
                _option_id(pair.ret, outbound=False),
            ),
            _keys(
                round(pair.total, 2),
                pair.out.duration + pair.ret.duration,
                pair.out.stops + pair.ret.stops,
            ),
            rank,
        )
        for rank, pair in enumerate(itineraries)
    ]


def pair_payload(pairs: list[ConfirmedPair], stale: StaleCheck = never_stale) -> dict:
    """The browser payload of the confirmed round trips."""
    return {
        "pairs": [
            {
                **row.itinerary.to_dict(),
                "stale": stale(row.itinerary.fetched_at),
                "id": row.id,
                "city_key": row.itinerary.city_key,
                "stay_minutes": stay_minutes(row.itinerary.out, row.itinerary.ret),
                "keys": row.keys,
                "rank": row.rank,
            }
            for row in pairs
        ]
    }


@dataclass(slots=True)
class OutboundProjection:
    settings: SearchSettings
    stale: StaleCheck = never_stale
    options: dict[str, dict] = field(default_factory=dict)
    outbound_groups: list[dict] = field(default_factory=list)
    return_groups: dict[str, dict] = field(default_factory=dict)
    returns_by_outbound: dict[str, list[dict]] = field(default_factory=dict)
    _flights: dict[str, FlightOption] = field(default_factory=dict)
    _return_groups_by_outbound: dict[str, list[str]] = field(default_factory=dict)

    def payload(self) -> dict:
        return {
            "options": self.options,
            "outbound_groups": self.outbound_groups,
            "returns_by_outbound": self.returns_by_outbound,
        }

    def pair(
        self, outbound_id: str, return_id: str
    ) -> tuple[FlightOption, FlightOption] | None:
        """The flights of a listed outbound/return combination, or None."""
        outbound = self._flights.get(outbound_id)
        inbound = self._flights.get(return_id)
        if outbound is None or inbound is None:
            return None
        for group_id in self._return_groups_by_outbound.get(outbound_id, ()):
            if return_id in self.return_groups[group_id]["options"]:
                return outbound, inbound
        return None

    def add_options(self, flights: list[FlightOption], *, outbound: bool) -> list[str]:
        timestamp_field = "arrival_utc" if outbound else "departure_utc"
        flight_timestamp = arrival_utc if outbound else departure_utc
        ids = []
        for flight in flights:
            flight_id = _option_id(flight, outbound=outbound)
            ids.append(flight_id)
            self._flights[flight_id] = flight
            url = None
            try:
                url = leg_url(flight, self.settings)
            except Exception:
                logger.debug("Could not create one-way booking link", exc_info=True)
            self.options[flight_id] = {
                **_option_payload(flight, self.stale),
                "booking_url": url,
                timestamp_field: flight_timestamp(flight),
            }
        return ids

    def add_outbound_group(self, group: dict, return_groups: list[str]) -> None:
        self.outbound_groups.append(group)
        for flight_id in group["options"]:
            self._return_groups_by_outbound[flight_id] = return_groups

    def rank_outbounds(self) -> None:
        """Give each listed outbound its return entries, sort keys and rank.

        Each compatible return of a listed outbound becomes an entry in
        ``returns_by_outbound`` with the keys of the round trip of both
        flights, its rank among the returns, the stay between them and the
        older fetch time of both with its stale mark, so the browser only
        sorts and shows them (ADR 0010). The keys of the outbound take the
        cheapest, the shortest and the most direct of those entries, each
        chosen on its own; without a compatible return they are ``None``.
        ``trip_fetched_at`` and ``trip_stale`` give the age of the round trip
        whose price the keys name, the first cheapest entry; without one they
        are ``None`` and ``False``. The rank is the order of the groups and
        their options, the order of the search core.
        """
        listed = [flight_id for g in self.outbound_groups for flight_id in g["options"]]
        for rank, flight_id in enumerate(listed):
            outbound = self.options[flight_id]
            entries: list[dict] = []
            for group_id in self._return_groups_by_outbound[flight_id]:
                group = self.return_groups[group_id]
                for return_id in group["options"]:
                    inbound = self.options[return_id]
                    if not _compatible_instants(
                        outbound["arrival_utc"], inbound["departure_utc"]
                    ):
                        continue
                    fetched_at = older_fetch(
                        self._flights[flight_id], self._flights[return_id]
                    )
                    entries.append(
                        {
                            "id": return_id,
                            "date": group["date"],
                            "keys": _keys(
                                round(
                                    self._flights[flight_id].price
                                    + self._flights[return_id].price,
                                    2,
                                ),
                                outbound["duration"] + inbound["duration"],
                                outbound["stops"] + inbound["stops"],
                            ),
                            "rank": len(entries),
                            "stay_minutes": stay_minutes(
                                self._flights[flight_id], self._flights[return_id]
                            ),
                            "fetched_at": moment_json(fetched_at),
                            "stale": self.stale(fetched_at),
                        }
                    )
            self.returns_by_outbound[flight_id] = entries
            outbound["keys"] = (
                {
                    key: min(entry["keys"][key] for entry in entries)
                    for key in ("price", "travel", "stops")
                }
                if entries
                else None
            )
            cheapest = cheapest_return(entries)
            outbound["trip_fetched_at"] = cheapest["fetched_at"] if cheapest else None
            outbound["trip_stale"] = cheapest["stale"] if cheapest else False
            outbound["rank"] = rank

    def booking_url(self, outbound_id: str, return_id: str) -> str | None:
        for group_id in self._return_groups_by_outbound.get(outbound_id, ()):
            if return_id in self.return_groups[group_id]["options"]:
                if not _compatible_instants(
                    self.options[outbound_id]["arrival_utc"],
                    self.options[return_id]["departure_utc"],
                ):
                    return None
                return itinerary_url(
                    self._flights[outbound_id], self._flights[return_id], self.settings
                )
        return None


def project_outbound_choices(
    result: SearchResult, stale: StaleCheck = never_stale
) -> OutboundProjection:
    """Index each filtered flight once and connect valid city/date groups."""
    request = result.request
    projection = OutboundProjection(request.settings, stale)
    return_groups_by_out: dict[OptionKey, list[str]] = {}
    return_ids: dict[OptionKey, str] = {}

    @cache
    def filtered(key: OptionKey) -> list[FlightOption]:
        return eligible_options(
            key,
            result.options,
            depart_window=request.depart_window,
            return_window=request.return_window,
            airlines=request.airlines,
            allow_codeshare=request.allow_codeshare,
        )

    for candidate in result.shortlist:
        city = candidate.city
        depart, ret = candidate.pair.depart, candidate.pair.ret
        out_key: OptionKey = (city.key, depart, "out")
        return_key: OptionKey = (city.key, ret, "ret")
        outbound = filtered(out_key)
        inbound = filtered(return_key)
        if not outbound or not inbound:
            continue
        if return_key not in return_ids:
            group_id = _content_id(*return_key)
            return_ids[return_key] = group_id
            projection.return_groups[group_id] = {
                "date": ret.isoformat(),
                "options": projection.add_options(inbound, outbound=False),
            }
        if out_key not in return_groups_by_out:
            group = {
                "city_key": city.key,
                "city": city.display,
                "country": city.country,
                "date": depart.isoformat(),
                "options": projection.add_options(outbound, outbound=True),
            }
            return_groups_by_out[out_key] = []
            projection.add_outbound_group(group, return_groups_by_out[out_key])
        return_group_id = return_ids[return_key]
        return_groups = return_groups_by_out[out_key]
        if return_group_id not in return_groups:
            return_groups.append(return_group_id)
    projection.rank_outbounds()
    return projection


def pending_by_city(result: SearchResult) -> dict[str, dict]:
    """Per city with unconfirmed candidates: its name and lowest estimate."""
    confirmed = {(c.city.key, c.pair) for c in result.shortlist}
    remaining: dict[str, list] = {}
    for candidate in result.candidates:
        key = candidate.city.key
        if (key, candidate.pair) not in confirmed:
            remaining.setdefault(key, []).append(candidate)
    pending = {}
    for key, candidates in remaining.items():
        city = candidates[0].city
        pending[key] = {
            "city": city.display,
            "country": city.country,
            "low": min(candidate.estimate for candidate in candidates),
        }
    return pending
