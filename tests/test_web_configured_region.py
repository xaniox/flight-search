"""The configured destination is the region ``configured``.

config.toml cannot name a region ``configured``, so the browser's form and its
link use that name, without ``@``, for the configured destination; a region of
the config keeps its own name.
"""

from datetime import date, timedelta
from unittest.mock import Mock

from test_web_target_defaults import AIRPORTS

from flight_search.config import BUILT_IN_REGIONS, KARLSRUHE, Region, SearchSettings
from flight_search.destinations import BrowserDestinationChoice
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
            origins=("FRA",),
            destination=BrowserDestinationChoice(configured_default=("LIS", "SXB")),
            center=KARLSRUHE,
            settings=SearchSettings(),
            max_requests=10,
            max_candidates=4,
        ),
        known_regions={**BUILT_IN_REGIONS, **configured_regions},
        search_runner=Mock(),
        airport_loader=lambda *, include_small: AIRPORTS,
    ).test_client()
    return client.get("/api/catalogs").get_json()


def test_configured_destination_is_the_region_configured():
    catalog = catalogs({"@configured": Region(countries=frozenset({"PT"}))})

    # The label of the region sits beside the regions, not
    # among the defaults, which hold only fields of the request body.
    assert catalog["configured_destination"] == {
        "id": "configured",
        "label": "Configured · LIS, SXB",
    }
    assert "configured_destination" not in catalog["defaults"]
    assert catalog["defaults"]["region"] == ["configured"]
    # A region of the config keeps its name, after the built-in ones.
    assert catalog["regions"] == ["configured", "europe", "@configured"]
