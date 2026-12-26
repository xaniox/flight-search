"""Every city of the shipped airports can be confirmed in one request with all
origins (AGENTS.md, Hard constraints). A unit test, because it holds for every
city of the data and a search shows only a few."""

from flight_search.airports import build_city_groups, load_airports
from flight_search.fli_api import MAX_AIRPORTS_PER_REQUEST
from flight_search.roundtrip import MAX_ROUNDTRIP_ORIGINS


def test_every_city_group_fits_one_request_with_all_origins():
    groups = build_city_groups(load_airports())
    largest = max(len(group.codes) for group in groups)
    assert largest + MAX_ROUNDTRIP_ORIGINS <= MAX_AIRPORTS_PER_REQUEST
