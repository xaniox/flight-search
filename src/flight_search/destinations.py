"""Which destination airports a search covers, free of argparse."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field, replace

from flight_search.airports import AirportInfo, filter_airports
from flight_search.config import EUROPE, Coordinate, Region


@dataclass(frozen=True, slots=True)
class DestinationChoice:
    """What the user asked for; ``codes`` override everything else.

    ``added_codes`` join the selection of ``codes`` or of the region and the
    countries, each airport once. ``exclude_countries`` (upper-case ISO codes)
    leaves those countries out of region, country and radius selections, never
    out of explicit ``codes`` or ``added_codes``; ``exclude_codes`` removes
    airports from every part.
    """

    codes: tuple[str, ...] = ()
    countries: frozenset[str] = frozenset()
    region: str = "europe"
    max_distance_km: float | None = None
    exclude_codes: frozenset[str] = frozenset()
    include_small: bool = False
    exclude_countries: frozenset[str] = frozenset()
    added_codes: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True, kw_only=True)
class BrowserDestinationChoice:
    """The union of selected regions, countries and airports in the browser.

    ``codes`` are the individually chosen airports, each fetched alone
    (ADR 0004).
    """

    regions: tuple[str, ...] = ()
    countries: frozenset[str] = frozenset()
    codes: tuple[str, ...] = ()
    configured_regions: Mapping[str, Region] = field(default_factory=dict)
    configured_default: DestinationChoice | None = None
    max_distance_km: float | None = None
    exclude_codes: frozenset[str] = frozenset()
    include_small: bool = False
    exclude_countries: frozenset[str] = frozenset()


def in_region(airport: AirportInfo, region: Region) -> bool:
    """Whether ``airport`` lies on one of the region's continents or in one of
    its countries."""
    return airport.continent in region.continents or airport.country in region.countries


def _destination_pool(
    airports: tuple[AirportInfo, ...],
    codes: tuple[str, ...],
    countries: frozenset[str],
    include_small: bool = False,
    exclude_countries: frozenset[str] = frozenset(),
) -> tuple[AirportInfo, ...]:
    """The airports a destination choice draws from.

    Small airports count only when named by code or when ``include_small`` is
    set. Explicit codes or countries choose from the whole snapshot; otherwise
    the region ``europe`` applies. ``exclude_countries`` applies only when no
    codes are given, so explicit codes are always kept.
    """
    if not include_small:
        named = {code.upper() for code in codes}
        airports = tuple(a for a in airports if not a.is_small or a.iata in named)
    if codes:
        return airports
    if exclude_countries:
        airports = tuple(a for a in airports if a.country not in exclude_countries)
    if countries:
        return airports
    return tuple(a for a in airports if in_region(a, EUROPE))


def explicit_codes(
    choice: DestinationChoice | BrowserDestinationChoice,
) -> frozenset[str]:
    """The codes a choice names one by one, fetched alone (ADR 0004).

    Codes of ``--dest`` count like those of ``--add-dest``; a browser choice
    names its individually chosen airports and those of its configured preset.
    """
    if isinstance(choice, BrowserDestinationChoice):
        preset = choice.configured_default
        return frozenset(code.upper() for code in choice.codes) | (
            explicit_codes(preset) if preset is not None else frozenset()
        )
    return frozenset(code.upper() for code in (*choice.added_codes, *choice.codes))


def select_destinations(
    choice: DestinationChoice | BrowserDestinationChoice,
    *,
    airports: tuple[AirportInfo, ...],
    center: Coordinate,
) -> tuple[tuple[AirportInfo, ...], list[str]]:
    """The selected airports and the warnings about unknown codes."""
    if isinstance(choice, BrowserDestinationChoice):
        return _select_browser_destinations(choice, airports=airports, center=center)
    if not choice.added_codes:
        return _select_choice(choice, airports=airports, center=center)

    selected, warnings = _select_choice(
        replace(choice, added_codes=()), airports=airports, center=center
    )
    added, added_warnings = _select_choice(
        replace(choice, codes=choice.added_codes, added_codes=()),
        airports=airports,
        center=center,
    )
    by_code = {airport.iata: airport for airport in selected}
    for airport in added:
        by_code.setdefault(airport.iata, airport)
    return tuple(by_code.values()), warnings + added_warnings


def _select_choice(
    choice: DestinationChoice,
    *,
    airports: tuple[AirportInfo, ...],
    center: Coordinate,
) -> tuple[tuple[AirportInfo, ...], list[str]]:
    weekend = choice.region == "weekend"
    if choice.codes:
        known = {a.iata for a in airports}
        warnings = [
            f"Unknown or unsupported destination code: {code}"
            for code in choice.codes
            if code not in known
        ]
        known_codes = tuple(code for code in choice.codes if code in known)
        if not known_codes:
            return (), warnings
        selected = filter_airports(
            _destination_pool(
                airports, choice.codes, frozenset(), choice.include_small
            ),
            codes=known_codes,
            exclude=choice.exclude_codes,
        )
        return selected, warnings

    selected = filter_airports(
        _destination_pool(
            airports,
            (),
            choice.countries,
            choice.include_small,
            choice.exclude_countries,
        ),
        countries=choice.countries,
        max_distance_km=choice.max_distance_km if weekend else None,
        center=center,
        exclude=choice.exclude_codes,
    )
    return selected, []


def _select_browser_destinations(
    choice: BrowserDestinationChoice,
    *,
    airports: tuple[AirportInfo, ...],
    center: Coordinate,
) -> tuple[tuple[AirportInfo, ...], list[str]]:
    common = DestinationChoice(
        max_distance_km=choice.max_distance_km,
        exclude_codes=choice.exclude_codes,
        include_small=choice.include_small,
        exclude_countries=choice.exclude_countries,
    )
    subsets = []
    if choice.configured_default is not None:
        subsets.append(
            replace(
                choice.configured_default,
                exclude_codes=choice.exclude_codes
                | choice.configured_default.exclude_codes,
            )
        )
    if choice.countries:
        subsets.append(replace(common, countries=choice.countries))
    if choice.codes:
        subsets.append(replace(common, codes=choice.codes))
    for region in choice.regions:
        if region in ("europe", "weekend"):
            subsets.append(replace(common, region=region))
        elif region in choice.configured_regions:
            countries = choice.configured_regions[region].countries
            if countries:
                subsets.append(replace(common, countries=countries))
        else:
            raise ValueError(f"Unknown destination region: {region!r}")

    by_code: dict[str, AirportInfo] = {}
    warnings = []
    for subset in subsets:
        selected, subset_warnings = select_destinations(
            subset, airports=airports, center=center
        )
        by_code.update((airport.iata, airport) for airport in selected)
        warnings.extend(subset_warnings)
    return tuple(by_code[code] for code in sorted(by_code)), warnings
