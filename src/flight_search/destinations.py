"""Which destination airports a search covers, free of argparse.

A choice is the union of its regions, its countries and the airports it names
(ADR 0016); ``select_destinations`` is the one place that turns it into
airports.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Literal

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
    ``codes`` are the airports named one by one; they and the regions'
    ``airports`` are fetched alone (ADR 0004). ``exclude_countries`` leaves
    countries out of the regions' continents, countries and radius and out of
    ``countries``, never out of named airports; ``exclude_codes`` removes
    airports from every part.
    """

    regions: Mapping[str, Region] = field(default_factory=dict)
    countries: frozenset[str] = frozenset()
    codes: tuple[str, ...] = ()
    exclude_codes: frozenset[str] = frozenset()
    include_small: bool = False
    exclude_countries: frozenset[str] = frozenset()


@dataclass(frozen=True, slots=True)
class Selection:
    """The selected airports, sorted by IATA code, and the warnings.

    ``explicit`` are the selected airports named by code, directly or by a
    region, the ones fetched alone (ADR 0004).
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


def in_region(
    airport: AirportInfo, region: Region, *, center: Coordinate | None
) -> bool:
    """Whether ``airport`` lies on one of the region's continents, in one of
    its countries, or within its ``within_km`` of ``center``: the broad part of
    the region, without the airports it names.

    A region with ``within_km`` needs a ``center``; the config file refuses
    one without ``home``.
    """
    if region.within_km is not None and center is None:
        raise ValueError("A region with within_km needs a centre")
    return (
        airport.continent in region.continents
        or airport.country in region.countries
        or (
            region.within_km is not None
            and center is not None
            and distance_km(airport, center) <= region.within_km
        )
    )


def unknown_code_message(
    kind: Literal["destination", "country", "continent"], code: str
) -> str:
    """The words for a ``code`` of ``kind`` the snapshot does not know: the
    warning of a plan and, filled in by the browser, the error at its field
    (ADR 0012)."""
    if kind == "destination":
        return f"Unknown or unsupported destination code: {code}"
    return f"Unknown {kind} code: {code}"


def select_destinations(
    choice: DestinationChoice,
    *,
    airports: tuple[AirportInfo, ...],
    center: Coordinate | None,
    origins: Iterable[str] = (),
) -> Selection:
    """The airports of ``choice``; ``center`` is where ``within_km`` counts from.

    The search's ``origins`` are never destinations: they are dropped like
    ``exclude_codes``, but not checked against the snapshot.

    Continents, countries and radii draw from the pool: no small airport
    unless ``include_small``, no airport of ``exclude_countries``. Airports
    named by code, directly or by a region, come from the whole snapshot.
    A code the snapshot does not know, small airports included, is a warning
    whatever its source, an excluded country too; the rest of the choice is
    selected (ADR 0016).
    """
    by_code = {airport.iata: airport for airport in airports}
    regions = tuple(choice.regions.values())
    named_codes = tuple(
        dict.fromkeys(
            code.upper()
            for code in (*choice.codes, *(c for r in regions for c in r.airports))
        )
    )
    excluded_codes = sorted(choice.exclude_codes)
    countries = choice.countries.union(*(region.countries for region in regions))
    continents = frozenset().union(*(region.continents for region in regions))
    warnings = (
        *(
            unknown_code_message("destination", code)
            for code in dict.fromkeys((*named_codes, *excluded_codes))
            if code not in by_code
        ),
        *(
            unknown_code_message("country", code)
            for code in sorted(
                (countries | choice.exclude_countries) - {a.country for a in airports}
            )
        ),
        *(
            unknown_code_message("continent", code)
            for code in sorted(continents - {a.continent for a in airports})
        ),
    )
    named = {code for code in named_codes if code in by_code}
    broad = {
        airport.iata
        for airport in airports
        if (choice.include_small or not airport.is_small)
        and airport.country not in choice.exclude_countries
        and (
            airport.country in choice.countries
            or any(in_region(airport, region, center=center) for region in regions)
        )
    }
    chosen = (broad | named) - choice.exclude_codes - frozenset(origins)
    return Selection(
        destinations=tuple(by_code[code] for code in sorted(chosen)),
        explicit=frozenset(named & chosen),
        warnings=warnings,
    )
