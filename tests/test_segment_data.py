"""Segment data: operating airline and self-transfer.

Every leg records the airline that operates it (the selling one when fli
reports none), every option whether it is a self-transfer; both travel through
the cache and the JSON output.
"""

from __future__ import annotations

import json
from datetime import datetime

import pytest
from fake_flights import (
    fake_detail_results,
    flight_leg,
    flight_option,
    use_provider,
)
from test_cli_golden import BASE_ARGS, REGION_ARGS, FrozenDate, load_golden_airports

from flight_search import cli
from flight_search.combine import LEG_ADAPTER, OPTION_ADAPTER, FlightOption


def _when(hour: int = 10) -> datetime:
    return datetime(2026, 11, 13, hour, 0)


def _single_option(leg=None, *, self_transfer=False) -> FlightOption:
    leg = leg or flight_leg("MUC", "ATH", _when(), airline=("A3", "Aegean"))
    return flight_option([leg], self_transfer=self_transfer)


# --- Old keys survive the dicts ----------------------------------------------

OLD_LEG_DICT = {
    "airline": "A3",
    "airline_name": "Aegean",
    "flight_number": "100",
    "origin": "MUC",
    "destination": "ATH",
    "departure": "2026-11-13T10:00:00",
    "arrival": "2026-11-13T12:00:00",
    "duration": 120,
    "aircraft": None,
    "overnight": False,
}
OLD_OPTION_KEYS = {
    "price": 50.0,
    "currency": "EUR",
    "departure": "2026-11-13T10:00:00",
    "arrival": "2026-11-13T12:00:00",
    "stops": 0,
    "duration": 120,
}


def _operated_option(self_transfer=True) -> FlightOption:
    leg = flight_leg(
        "MUC", "ATH", _when(), airline=("A3", "Aegean"), operating=("OA", "Olympic Air")
    )
    return _single_option(leg, self_transfer=self_transfer)


def test_leg_dict_carries_operating_airline_and_round_trips():
    leg = _operated_option().legs[0]

    data = LEG_ADAPTER.dump_python(leg, mode="json")

    assert data["operating_airline"] == "OA"
    assert data["operating_airline_reported"] is True
    assert LEG_ADAPTER.validate_python(data) == leg


def test_leg_without_operator_round_trips_as_unreported():
    leg = flight_leg("MUC", "ATH", _when(), airline=("A3", "Aegean"))

    data = LEG_ADAPTER.dump_python(leg, mode="json")

    assert data["operating_airline"] == "A3"
    assert data["operating_airline_reported"] is False
    assert LEG_ADAPTER.validate_python(data) == leg


def test_leg_with_an_empty_operator_takes_the_seller_through_the_adapter():
    data = LEG_ADAPTER.dump_python(
        flight_leg("MUC", "ATH", _when(), airline=("A3", "Aegean")), mode="json"
    )
    data["operating_airline"] = ""

    assert LEG_ADAPTER.validate_python(data).operating_airline == "A3"


@pytest.mark.parametrize("self_transfer", [True, False])
def test_option_dict_carries_self_transfer_and_round_trips(self_transfer):
    option = _operated_option(self_transfer)

    data = OPTION_ADAPTER.dump_python(option, mode="json")

    assert data["self_transfer"] is self_transfer
    assert OPTION_ADAPTER.validate_python(data) == option


def test_dicts_keep_every_old_key_with_its_value_in_output_order():
    option = _operated_option()

    data = OPTION_ADAPTER.dump_python(option, mode="json")

    assert {key: data[key] for key in OLD_OPTION_KEYS} == OLD_OPTION_KEYS
    leg_data = data["legs"][0]
    assert {key: leg_data[key] for key in OLD_LEG_DICT} == OLD_LEG_DICT
    assert list(data) == [*OLD_OPTION_KEYS, "self_transfer", "legs", "fetched_at"]
    assert list(leg_data) == [
        *list(OLD_LEG_DICT)[:-1],
        "operating_airline",
        "operating_airline_reported",
        "overnight",
    ]


@pytest.fixture
def offline_roundtrip(monkeypatch, tmp_path):
    """The offline setup of the golden-master test of ``roundtrip``."""
    use_provider(monkeypatch, fake_detail_results)
    monkeypatch.setattr(cli, "load_airports", load_golden_airports)
    monkeypatch.setattr(cli, "date", FrozenDate)
    monkeypatch.setenv("COLUMNS", "120")
    monkeypatch.setenv("LINES", "40")
    monkeypatch.setenv("NO_COLOR", "1")
    monkeypatch.setenv("TERM", "dumb")
    for name in ("FORCE_COLOR", "TTY_COMPATIBLE", "TTY_INTERACTIVE", "CLICOLOR_FORCE"):
        monkeypatch.delenv(name, raising=False)
    return tmp_path / "cache"


def test_roundtrip_json_carries_operating_airline_and_self_transfer(
    offline_roundtrip, capsys
):
    code = cli.main(
        [
            *BASE_ARGS,
            *REGION_ARGS,
            "--cache-dir",
            str(offline_roundtrip),
            "--format",
            "json",
        ]
    )
    payload = json.loads(capsys.readouterr().out)

    assert code == 0
    assert payload["results"]
    for result in payload["results"]:
        for direction in ("outbound", "return"):
            option = result[direction]
            assert option["self_transfer"] is False
            assert option["legs"]
            for leg in option["legs"]:
                # The fake reports no operator, so the selling airline operates.
                assert leg["operating_airline"] == leg["airline"]
