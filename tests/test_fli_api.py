"""The adapter in front of fli: the one place where tests see provider rows.

Every other test fakes the provider at the public functions of ``fli_api``
(``fake_flights.use_provider``); the tests here check the conversion of
provider rows into ``FlightOption`` values and the real request path.
"""

from datetime import date, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

import pytest
from test_oneway_cli import _run, cache_dir, transport  # noqa: F401  (pytest fixtures)

from flight_search import cli, fli_api
from flight_search.cache import Cache
from flight_search.combine import FlightOption
from flight_search.config import SearchSettings
from flight_search.detail import fetch_options
from flight_search.fli_api import RequestBudget, options_from_results
from flight_search.windows import HourBounds

# The real provider functions, which other tests' fakes replace.
DETAIL_RESULTS = fli_api.detail_results
ROUNDTRIP_PRICE = fli_api.roundtrip_price

MISSING = object()


class FakeAirport:
    def __init__(self, code: str) -> None:
        self.name = code
        self.value = code


class FakeAirline:
    def __init__(self, code: str, name: str) -> None:
        self.name = code
        self.value = name


class FakeLeg:
    def __init__(self, origin, destination, when, minutes, airline, number):
        self.airline = FakeAirline(*airline)
        self.flight_number = number
        self.departure_airport = FakeAirport(origin)
        self.arrival_airport = FakeAirport(destination)
        self.departure_datetime = when
        self.arrival_datetime = when + timedelta(minutes=minutes)
        self.duration = minutes
        self.aircraft = None


class SegmentLeg(FakeLeg):
    """A fli leg whose operator can be an airline, None or absent."""

    def __init__(self, origin, destination, when, airline, operating: Any = MISSING):
        super().__init__(origin, destination, when, 120, airline, "100")
        if operating is not MISSING:
            self.operating_airline = (
                None if operating is None else FakeAirline(*operating)
            )


class SegmentResult:
    """A fli result whose self-transfer flag can be a bool, None or absent."""

    def __init__(self, legs, price=50.0, self_transfer=MISSING):
        self.legs = legs
        self.price = price
        self.currency = "EUR"
        self.duration = sum(leg.duration for leg in legs)
        self.stops = len(legs) - 1
        if self_transfer is not MISSING:
            self.self_transfer = self_transfer


DAY = date(2026, 11, 13)
ROW = SegmentResult(
    [SegmentLeg("FRA", "BCN", datetime(2026, 11, 13, 7, 10), ("LH", "Lufthansa"))]
)


def _record_detail_results(monkeypatch, results=None):
    calls = []

    def fake(*args, **kwargs):
        calls.append((args, kwargs))
        return results if results is not None else []

    monkeypatch.setattr(fli_api, "_search_results", fake)
    return calls


def test_fetch_leg_out_searches_home_to_codes(monkeypatch):
    calls = _record_detail_results(monkeypatch, results=[ROW, (ROW, ROW)])
    settings = SearchSettings()
    restrictions = HourBounds(earliest_departure=6)

    result = fli_api.fetch_leg(
        ("FRA", "STR"), ("BCN", "PMI"), DAY, "out", restrictions, settings
    )

    assert result == fli_api.options_from_results([ROW])
    assert all(isinstance(option, FlightOption) for option in result)
    ((args, _),) = calls
    assert args == (["FRA", "STR"], ["BCN", "PMI"], DAY, restrictions, settings)


def test_fetch_leg_ret_searches_codes_to_home(monkeypatch):
    calls = _record_detail_results(monkeypatch)
    settings = SearchSettings()
    restrictions = HourBounds(earliest_departure=6)

    result = fli_api.fetch_leg(
        ("FRA", "STR"), ("BCN", "PMI"), DAY, "ret", restrictions, settings
    )

    assert result == []
    ((args, _),) = calls
    assert args == (["BCN", "PMI"], ["FRA", "STR"], DAY, restrictions, settings)


def test_fetch_leg_passes_none_restrictions_through(monkeypatch):
    calls = _record_detail_results(monkeypatch)

    fli_api.fetch_leg(("FRA",), ("BCN",), DAY, "out", None, SearchSettings())

    ((args, _),) = calls
    assert args[3] is None


def test_detail_fetch_options_routes_through_fetch_leg(monkeypatch, tmp_path):
    seen = []

    def fake_fetch_leg(home, codes, day, direction, restrictions, settings):
        seen.append((home, codes, day, direction, restrictions, settings))
        return []

    monkeypatch.setattr(fli_api, "fetch_leg", fake_fetch_leg, raising=False)
    monkeypatch.setattr(fli_api, "_search_results", lambda *a, **k: [])
    settings = SearchSettings()

    fetch_options(
        home=("FRA",),
        city_codes=("BCN",),
        day=DAY,
        direction="ret",
        restrictions=None,
        settings=settings,
        cache=Cache(directory=tmp_path, ttl=timedelta(0)),
        budget=RequestBudget(),
    )

    assert seen == [(("FRA",), ("BCN",), DAY, "ret", None, settings)]


def test_discovery_worker_routes_through_fetch_leg(monkeypatch, tmp_path):
    from flight_search.discover import run_discovery
    from flight_search.windows import DepartureWindow, ReturnWindow

    seen = []

    def fake_fetch_leg(home, codes, day, direction, restrictions, settings):
        seen.append((tuple(home), tuple(codes), day, direction))
        return []

    monkeypatch.setattr(fli_api, "fetch_leg", fake_fetch_leg, raising=False)
    monkeypatch.setattr(fli_api, "_search_results", lambda *a, **k: [])

    run_discovery(
        destinations=("BCN",),
        home=("FRA",),
        depart_dates=[DAY],
        return_dates=[DAY + timedelta(days=2)],
        depart_window=DepartureWindow(),
        return_window=ReturnWindow(),
        settings=SearchSettings(),
        cache=Cache(directory=tmp_path, ttl=timedelta(0)),
        budget=RequestBudget(100),
        batch_size=2,
        concurrency=1,
    )

    assert sorted(seen) == [
        (("FRA",), ("BCN",), DAY, "out"),
        (("FRA",), ("BCN",), DAY + timedelta(days=2), "ret"),
    ]


def test_resolve_airport_returns_the_upper_case_code():
    assert fli_api.resolve_airport("fra") == "FRA"
    with pytest.raises(ValueError, match="Unknown airport"):
        fli_api.resolve_airport("XXQ")


@pytest.mark.parametrize(
    ("call", "status_code"),
    [
        (
            lambda: fli_api.fetch_leg(
                ("FRA",), ("BCN",), DAY, "out", None, SearchSettings()
            ),
            429,
        ),
        (
            lambda: fli_api.roundtrip_price(
                ["FRA"], ["BCN"], DAY, DAY, SearchSettings()
            ),
            429,
        ),
        (
            lambda: fli_api.fetch_leg(
                ("FRA",), ("BCN",), DAY, "out", None, SearchSettings()
            ),
            None,
        ),
    ],
    ids=["fetch-http", "roundtrip-http", "fetch-other"],
)
def test_provider_failures_leave_as_provider_error(monkeypatch, call, status_code):
    # The provider's own errors, reached through the adapter's namespace.
    def fail(*args, **kwargs):
        if status_code is None:
            raise fli_api.SearchClientError("no payload")
        raise fli_api.SearchHTTPError("Rate limited", status_code=status_code)

    monkeypatch.setattr(fli_api, "_search_results", fail)

    with pytest.raises(fli_api.ProviderError) as caught:
        call()

    assert caught.value.status_code == status_code
    assert caught.value.kind == (
        "SearchClientError" if status_code is None else "SearchHTTPError"
    )


# --- Conversion of provider rows ---------------------------------------------


def _when(hour: int = 10) -> datetime:
    return datetime(2026, 11, 13, hour, 0)


def _single_option(leg=None, *, self_transfer=MISSING) -> FlightOption:
    leg = leg or SegmentLeg("MUC", "ATH", _when(), ("A3", "Aegean"))
    options = options_from_results([SegmentResult([leg], self_transfer=self_transfer)])
    assert len(options) == 1
    return options[0]


# --- Operating airline of each leg -------------------------------------------


def test_leg_records_operating_airline_reported_by_fli():
    leg = SegmentLeg(
        "MUC", "ATH", _when(), ("A3", "Aegean"), operating=("OA", "Olympic Air")
    )

    info = _single_option(leg).legs[0]

    assert info.airline == "A3"
    assert info.operating_airline == "OA"


def test_operating_airline_code_is_cleaned_like_airline():
    leg = SegmentLeg(
        "CTU", "ATH", _when(), ("_3U", "Sichuan"), operating=("_3U", "Sichuan")
    )

    info = _single_option(leg).legs[0]

    assert info.airline == "3U"
    assert info.operating_airline == "3U"


@pytest.mark.parametrize("operating", [None, MISSING], ids=["none", "missing"])
def test_leg_without_operator_records_selling_airline(operating):
    leg = SegmentLeg("MUC", "ATH", _when(), ("A3", "Aegean"), operating=operating)

    info = _single_option(leg).legs[0]

    assert info.airline == "A3"
    assert info.operating_airline == "A3"


def test_every_leg_of_a_connection_records_its_own_operator():
    legs = [
        SegmentLeg(
            "MUC", "ATH", _when(8), ("A3", "Aegean"), operating=("OA", "Olympic Air")
        ),
        SegmentLeg("ATH", "LCA", _when(12), ("A3", "Aegean"), operating=None),
    ]

    option = options_from_results([SegmentResult(legs)])[0]

    assert [leg.operating_airline for leg in option.legs] == ["OA", "A3"]


# --- Self-transfer of each option --------------------------------------------


@pytest.mark.parametrize(
    ("reported", "expected"),
    [(True, True), (False, False), (None, False), (MISSING, False)],
    ids=["true", "false", "none", "missing"],
)
def test_option_records_self_transfer(reported, expected):
    option = _single_option(self_transfer=reported)

    assert option.self_transfer is expected


@pytest.mark.parametrize(
    ("operating", "reported"),
    [(MISSING, False), (None, False), (("LH", "Lufthansa"), True)],
    ids=["missing", "none", "reported"],
)
def test_option_records_whether_the_provider_reported_an_operator(operating, reported):
    leg = SegmentLeg(
        "FRA", "BCN", datetime(2026, 11, 13, 7, 10), ("LH", "Lufthansa"), operating
    )

    option = options_from_results([SegmentResult([leg])])[0]

    assert option.legs[0].operating_airline_reported is reported


def test_options_from_results_skips_unpriced_and_tuple_rows():
    class FakeAirport:
        def __init__(self, name, value=None):
            self.name = name
            self.value = value or name

    class FakeAirline:
        name = "_XQ"
        value = "SunExpress"

    class FakeLeg:
        airline = FakeAirline()
        flight_number = "7152"
        departure_airport = FakeAirport("SXB")
        arrival_airport = FakeAirport("BCN")
        departure_datetime = datetime(2026, 11, 13, 14, 45)
        arrival_datetime = datetime(2026, 11, 13, 16, 35)
        duration = 110
        aircraft = "B737"

    class FakeResult:
        legs = (FakeLeg(),)
        price = 88.0
        currency = "EUR"
        duration = 110
        stops = 0

    class Unpriced(FakeResult):
        price = None

    options = options_from_results(
        [FakeResult(), Unpriced(), (FakeResult(), FakeResult())]
    )
    assert len(options) == 1
    assert options[0].origin == "SXB"
    assert options[0].destination == "BCN"
    assert options[0].legs[0].airline == "XQ"  # underscore stripped
    assert options[0].currency == "EUR"


def test_parse_booking_offers_maps_provider_rows(monkeypatch):
    from types import SimpleNamespace

    options = [
        SimpleNamespace(
            vendor_name="Opodo",
            price=134.0,
            currency="EUR",
            is_airline_direct=False,
            fare_name="Basic",
            booking_url="https://example.test/opodo",
        ),
        SimpleNamespace(
            vendor_name="Unpriced",
            price=None,
            currency="EUR",
            is_airline_direct=False,
            fare_name=None,
            booking_url=None,
        ),
    ]
    monkeypatch.setattr(
        "fli.search._wire.iter_wrb_chunks", lambda body: iter([object()])
    )
    monkeypatch.setattr(
        "fli.search._decoders.parse_booking_chunk", lambda chunk: options
    )

    offers = fli_api.parse_booking_offers(["body"])

    assert len(offers) == 1
    assert offers[0].vendor == "Opodo"
    assert offers[0].price == 134.0
    assert offers[0].booking_url == "https://example.test/opodo"


# --- The real request path -------------------------------------------------


def _palma_rows():
    """Provider rows of a direct and a dearer connecting flight to Palma."""
    at = datetime(2027, 3, 5)
    return [
        SegmentResult(
            [
                SegmentLeg(
                    "FRA", "PMI", at.replace(hour=7, minute=10), ("LH", "Lufthansa")
                )
            ],
            price=40.0,
        ),
        SegmentResult(
            [
                SegmentLeg("FRA", "BCN", at.replace(hour=9), ("VY", "Vueling")),
                SegmentLeg(
                    "BCN", "PMI", at.replace(hour=12, minute=30), ("VY", "Vueling")
                ),
            ],
            price=60.0,
        ),
    ]


@pytest.fixture
def request_search(cache_dir, monkeypatch):  # noqa: F811
    # Keep the real filter construction and replace only the network search.
    search = Mock(return_value=_palma_rows())
    monkeypatch.setattr(fli_api, "detail_results", DETAIL_RESULTS)
    monkeypatch.setattr(fli_api, "roundtrip_price", ROUNDTRIP_PRICE)
    monkeypatch.setattr(
        fli_api, "SearchFlights", lambda: SimpleNamespace(search=search)
    )
    return search


def test_max_stops_two_plus_is_the_roundtrip_setting_two():
    def built(max_stops):
        return cli._build_settings(
            SimpleNamespace(
                cabin="ECONOMY",
                max_stops=max_stops,
                adults=1,
                currency="EUR",
                country=None,
                language=None,
            )
        )

    settings = built("2+")
    assert settings.cache_key() == built("2").cache_key()

    filters = fli_api._detail_filters(
        [fli_api._airport("FRA")],
        [fli_api._airport("PMI")],
        date(2027, 3, 5),
        None,
        settings,
        return_date=date(2027, 3, 12),
    )
    assert filters.stops.name == "TWO_OR_FEWER_STOPS"


def test_max_stops_two_plus_passes_real_request_validation(
    cache_dir,  # noqa: F811
    request_search,
):
    assert _run(cache_dir, "--dest", "PMI", "--max-stops", "2+") == 0

    assert request_search.called
    for call in request_search.call_args_list:
        assert call.args[0].stops.name == "TWO_OR_FEWER_STOPS"


# The core checks the settings, the CLI reports its error.
@pytest.mark.parametrize(
    ("flag", "value", "name", "message"),
    [
        ("--max-stops", "many", "max_stops", "Invalid max_stops"),
        ("--cabin", "sleeper", "cabin", "Invalid cabin_class"),
        ("--adults", "-1", "adults", "greater than or equal to 0"),
        ("--adults", "0", "adults", "Total passengers must be between 1 and 9"),
        ("--adults", "10", "adults", "Total passengers must be between 1 and 9"),
    ],
)
def test_invalid_request_settings_fail_before_any_request(
    cache_dir,  # noqa: F811
    capsys,
    request_search,
    flag,
    value,
    name,
    message,
):
    assert _run(cache_dir, "--dest", "PMI", flag, value) == 2

    err = capsys.readouterr().err
    assert name in err
    assert message in err
    request_search.assert_not_called()
