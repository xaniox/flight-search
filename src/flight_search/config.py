"""Static configuration for the flight search tool."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType


@dataclass(frozen=True, slots=True)
class Coordinate:
    """A point on the globe in decimal degrees."""

    lat: float
    lon: float


@dataclass(frozen=True, slots=True, kw_only=True)
class Region:
    """A named set of airports: those on its continents, in its countries or
    within ``within_km`` of home, and the ``airports`` it names (ADR 0016).

    Continents are OurAirports' codes (``EU``, ``AS`` ...), countries ISO codes,
    airports IATA codes; named airports are fetched alone (ADR 0004).
    """

    countries: frozenset[str] = frozenset()
    continents: frozenset[str] = frozenset()
    airports: tuple[str, ...] = ()
    within_km: float | None = None


# Karlsruhe (city centre) — the home coordinate distances are measured from.
KARLSRUHE = Coordinate(49.013, 8.404)

DEFAULT_HOME_AIRPORTS = ("FKB", "STR", "SXB", "FRA")

# The region europe: OurAirports' continent EU, which covers the European part
# of Russia, and these countries whatever their continent. North Africa, Turkey
# and the Caucasus are added by ISO country code. Greece, Cyprus, Spain and
# Portugal belong completely: e.g. Rhodes, Kos and Cyprus are tagged "AS" and
# the Canaries "AF", so the continent alone would drop them; Portugal is listed
# so that Madeira and the Azores stay inside whatever their tag. Russia is
# deliberately not listed, so only its European part is in the region. Whole
# countries carry no per-airport exceptions: Ercan (ECN, Northern Cyprus) stays
# in because OurAirports lists it under CY (ADR 0008).
EUROPE_COUNTRIES = frozenset(
    {
        *("MA", "DZ", "TN", "LY", "EG", "EH"),  # North Africa
        *("TR", "GE", "AZ", "AM"),  # Turkey and the Caucasus
        *("GR", "CY", "ES", "PT"),  # completely, whatever the continent
    }
)
EUROPE = Region(continents=frozenset({"EU"}), countries=EUROPE_COUNTRIES)
# The only built-in region; the config file adds its own (ADR 0016).
BUILT_IN_REGIONS: Mapping[str, Region] = MappingProxyType({"europe": EUROPE})

MEDIUM_LARGE = frozenset({"large_airport", "medium_airport"})

DEFAULT_CURRENCY = "EUR"
DEFAULT_COUNTRY = "DE"
DEFAULT_LANGUAGE = "de-DE"

WEEKDAY_NAMES = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


@dataclass(frozen=True, slots=True)
class SearchSettings:
    """Everything that changes the Google Flights request itself."""

    cabin: str = "ECONOMY"
    max_stops: str = "ANY"
    adults: int = 1
    currency: str = DEFAULT_CURRENCY
    country: str | None = DEFAULT_COUNTRY
    language: str | None = DEFAULT_LANGUAGE

    def cache_key(self) -> dict[str, object]:
        return {
            "cabin": self.cabin,
            "max_stops": self.max_stops,
            "adults": self.adults,
            "currency": self.currency,
            "country": self.country,
            "language": self.language,
        }
