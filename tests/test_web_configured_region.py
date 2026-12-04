"""The configured destination is the region ``configured`` (LOG-DECISION-68).

config.toml cannot name a region ``configured``, so the browser's form and its
link use that name, without ``@``, for the configured destination; a region of
the config keeps its own name.
"""

from datetime import date, timedelta
from unittest.mock import Mock

from test_web_target_defaults import AIRPORTS

from flight_search.config import KARLSRUHE, SearchSettings
from flight_search.destinations import DestinationChoice
from flight_search.roundtrip import RoundtripQuery
from flight_search.web import create_app


def catalogs(configured_regions):
    start = date.today() + timedelta(days=7)
    start += timedelta(days=(4 - start.weekday()) % 7)
    client = create_app(
        RoundtripQuery(
            start=start.isoformat(),
            end=(start + timedelta(days=2)).isoformat(),
            depart_days=("fri",),
            return_days=("sun",),
            min_nights=2,
            max_nights=2,
            home=("FRA",),
            destination=DestinationChoice(codes=("LIS", "SXB")),
            center=KARLSRUHE,
            settings=SearchSettings(),
            max_requests=10,
            max_candidates=4,
        ),
        configured_regions=configured_regions,
        search_runner=Mock(),
        airport_loader=lambda *, include_small: AIRPORTS,
    ).test_client()
    return client.get("/api/catalogs").get_json()


def test_configured_destination_is_the_region_configured():
    catalog = catalogs({})

    assert catalog["defaults"]["configured_destination"]["id"] == "configured"
    assert catalog["defaults"]["regions"] == ["configured"]
    assert catalog["regions"][0] == "configured"


def test_a_region_of_the_config_never_shifts_the_configured_name():
    catalog = catalogs({"@configured": frozenset({"PT"})})

    assert catalog["defaults"]["configured_destination"]["id"] == "configured"
    assert catalog["regions"] == ["configured", "europe", "weekend", "@configured"]
