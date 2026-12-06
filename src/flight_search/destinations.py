"""Which destination airports a search covers, free of argparse.

A choice is the union of its regions, its countries and the airports it names
(ADR 0016); ``select_destinations`` is the one place that turns it into
airports.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field

from flight_search.airports import AirportInfo, distance_km
from flight_search.config import Coordinate, Region


class UnknownRegionError(ValueError):
    """A region name that is neither built in nor in the config file."""

    # The core's name of the destination choice in its errors.
    field = "destination"


@dataclass(frozen=True, slots=True, kw_only=True)
class DestinationChoice:
    """What the user chose: regions, countries and airports by code.

    ``regions`` are resolved (``resolve_regions``), in the order given.
    ``codes`` are the airports named one by one, each fetched alone
    (ADR 0004). ``exclude_countries`` leaves countries out of the regions and
    ``countries``, never out of ``codes``; ``exclude_codes`` removes airports
    from every part.
    """

    regions: Mapping[str, Region] = field(default_factory=dict)
    countries: frozenset[str] = frozenset()
    codes: tuple[str, ...] = ()
    exclude_codes: frozenset[str] = frozenset()
    include_small: bool = False
    exclude_countries: frozenset[str] = frozenset()


@dataclass(frozen=True, slots=True, kw_only=True)
class BrowserDestinationChoice:
    """A choice of the browser or of one-way, with the configured destination.

    ``configured_default`` holds the codes of the config file's ``dest``, the
    browser's preset (ADR 0007); they are named airports like ``codes``.
    """

    regions: Mapping[str, Region] = field(default_factory=dict)
    countries: frozenset[str] = frozenset()
    codes: tuple[str, ...] = ()
    configured_default: tuple[str, ...] = ()
    exclude_codes: frozenset[str] = frozenset()
    include_small: bool = False
    exclude_countries: frozenset[str] = frozenset()


@dataclass(frozen=True, slots=True)
class Selection:
    """The selected airports, sorted by IATA code, and the warnings.

    ``explicit`` are the selected airports named by code, the ones fetched
    alone (ADR 0004).
    """

    destinations: tuple[AirportInfo, ...]
    explicit: frozenset[str]
    warnings: tuple[str, ...]


def resolve_regions(
    names: Iterable[str], known: Mapping[str, Region]
) -> dict[str, Region]:
    """The regions of ``names``, in their order; an unknown name raises."""
    names = tuple(names)
    for name in names:
        if name not in known:
            raise UnknownRegionError(
                f"Unknown region {name}. Known regions: {', '.join(known)}."
            )
    return {name: known[name] for name in names}


def in_region(airport: AirportInfo, region: Region, *, center: Coordinate) -> bool:
    """Whether ``airport`` lies on one of the region's continents, in one of
    its countries, or within its ``within_km`` of ``center``."""
    return (
        airport.continent in region.continents
        or airport.country in region.countries
        or (
            region.within_km is not None
            and distance_km(airport, center) <= region.within_km
        )
    )


def select_destinations(
    choice: DestinationChoice | BrowserDestinationChoice,
    *,
    airports: tuple[AirportInfo, ...],
    center: Coordinate,
) -> Selection:
    """The airports of ``choice``; ``center`` is where ``within_km`` counts from.

    Regions and countries draw from the pool: no small airport unless
    ``include_small``, no airport of ``exclude_countries``. Airports named by
    code come from the whole snapshot; an unknown code is a warning.
    """
    named_codes = choice.codes
    if isinstance(choice, BrowserDestinationChoice):
        named_codes = (*choice.configured_default, *choice.codes)
    by_code = {airport.iata: airport for airport in airports}
    named_codes = tuple(dict.fromkeys(code.upper() for code in named_codes))
    warnings = tuple(
        f"Unknown or unsupported destination code: {code}"
        for code in named_codes
        if code not in by_code
    )
    named = {code for code in named_codes if code in by_code}
    broad = {
        airport.iata
        for airport in airports
        if (choice.include_small or not airport.is_small)
        and airport.country not in choice.exclude_countries
        and (
            airport.country in choice.countries
            or any(
                in_region(airport, region, center=center)
                for region in choice.regions.values()
            )
        )
    }
    chosen = (broad | named) - choice.exclude_codes
    return Selection(
        destinations=tuple(by_code[code] for code in sorted(chosen)),
        explicit=frozenset(named & chosen),
        warnings=warnings,
    )
