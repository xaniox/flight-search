"""The region europe: OurAirports' continent EU and its countries."""

import pytest
from airport_factory import airport as _airport
from search_inputs import KARLSRUHE

from flight_search.config import EUROPE
from flight_search.destinations import in_region


# Europe is the continent EU plus whole countries: Turkey and the Caucasus,
# all of North Africa, and Greece, Cyprus, Spain and Portugal whatever the
# continent of their islands. Russia counts only on the continent EU.
@pytest.mark.parametrize(
    ("iata", "country", "continent", "expected"),
    [
        ("XXX", "DE", "EU", True),
        ("XXX", "RU", "EU", True),
        ("XXX", "TR", "AS", True),
        ("XXX", "GE", "AS", True),
        ("XXX", "AZ", "AS", True),
        ("XXX", "AM", "AS", True),
        ("XXX", "MA", "AF", True),
        ("XXX", "DZ", "AF", True),
        ("XXX", "TN", "AF", True),
        ("XXX", "LY", "AF", True),
        ("XXX", "EG", "AF", True),
        ("XXX", "EH", "AF", True),
        ("RHO", "GR", "AS", True),
        ("LCA", "CY", "AS", True),
        ("TFS", "ES", "AF", True),
        ("FNC", "PT", "AF", True),
        ("PDL", "PT", "NA", True),
        ("XXX", "IL", "AS", False),
        ("OVB", "RU", "AS", False),
        ("XXX", "US", "NA", False),
    ],
)
def test_europe_by_continent_or_country(iata, country, continent, expected):
    assert (
        in_region(_airport(iata, country, continent), EUROPE, center=KARLSRUHE)
        is expected
    )
