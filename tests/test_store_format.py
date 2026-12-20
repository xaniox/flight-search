"""The stored option payload and the cache keys are pinned to their fields.

A field change of a stored type must not let older fetches be read with a
wrong value (comment above ``OPTION_FORMAT`` in ``store.py``): this file fails
until the change is recorded here and, where needed, the format is raised.
It does not replace the numbered migration steps of the cache database
(ADR 0017).
"""

from __future__ import annotations

import json
from dataclasses import MISSING, fields
from datetime import date, timedelta

from cache_db import connect

from flight_search.combine import FlightOption, LegInfo
from flight_search.config import SearchSettings
from flight_search.store import (
    MIN_READABLE_FORMAT,
    OPTION_FORMAT,
    FareQuery,
    LegQuery,
    open_store,
)
from flight_search.windows import HourBounds

# Every field of the option payload at each OPTION_FORMAT. Raising the format
# adds an entry with the full list; an entry never changes afterwards.
PAYLOAD_FIELDS: dict[int, dict[str, str]] = {
    1: {
        "FlightOption.price": "float",
        "FlightOption.currency": "str",
        "FlightOption.departure": "str",
        "FlightOption.arrival": "str",
        "FlightOption.stops": "int",
        "FlightOption.duration": "int",
        "FlightOption.self_transfer": "bool",
        "FlightOption.legs": "tuple[LegInfo, ...]",
        "LegInfo.airline": "str",
        "LegInfo.airline_name": "str",
        "LegInfo.flight_number": "str",
        "LegInfo.origin": "str",
        "LegInfo.destination": "str",
        "LegInfo.departure": "str",
        "LegInfo.arrival": "str",
        "LegInfo.duration": "int",
        "LegInfo.aircraft": "str | None",
        "LegInfo.operating_airline": "str",
        "LegInfo.operating_airline_reported": "bool",
        "LegInfo.overnight": "bool",
    },
}

# Fields added since the current format whose default is right for every
# older fetch, each with the reason; emptied when the format is raised.
DEFAULT_RIGHT_FOR_OLDER: dict[str, str] = {}

# The parts of the cache keys: every field of a query is part of its key.
LEG_KEY = (
    "trip_origins",
    "trip_destinations",
    "day",
    "direction",
    "restrictions",
    "settings",
    "provider",
)
FARE_KEY = ("origins", "destinations", "out_day", "ret_day", "settings")
SETTINGS_KEY = ("cabin", "max_stops", "adults", "currency", "country", "language")
RESTRICTIONS_KEY = (
    "earliest_departure",
    "latest_departure",
    "earliest_arrival",
    "latest_arrival",
)

PAYLOAD_HELP = """\
The stored option payload changed (store.OPTION_FORMAT = {format}).
{diff}
Follow the rule above OPTION_FORMAT in src/flight_search/store.py:
- A new field whose default is right for every older fetch: keep the format
  and add "Type.field": "<why the default is right>" to
  DEFAULT_RIGHT_FOR_OLDER in tests/test_store_format.py.
- A new field whose default would be wrong for older fetches, or a removed,
  renamed or retyped field: raise OPTION_FORMAT and MIN_READABLE_FORMAT, add
  PAYLOAD_FIELDS[{next}] with every current field, leave PAYLOAD_FIELDS[{format}]
  as it is and empty DEFAULT_RIGHT_FOR_OLDER."""

KEY_HELP = """\
The fields of a query or the parts of its cache key changed.
Every field of LegQuery, FareQuery, SearchSettings and HourBounds belongs in
the key (LegQuery/FareQuery identity, SearchSettings.cache_key,
restrictions_key); then update {name} in tests/test_store_format.py. A changed
key reads older fetches as misses; a new key column needs a numbered migration
step of the cache database (ADR 0017)."""


def payload_fields() -> dict[str, tuple[str, bool]]:
    """``Type.field`` -> (annotation, has a default) of every stored field."""
    stored = {}
    for kind in (FlightOption, LegInfo):
        for field in fields(kind):
            # The fetch time lives in the fetch's row, not in the payload.
            if (kind, field.name) == (FlightOption, "fetched_at"):
                continue
            has_default = (
                field.default is not MISSING or field.default_factory is not MISSING
            )
            stored[f"{kind.__name__}.{field.name}"] = (str(field.type), has_default)
    return stored


def payload_problems(
    current: dict[str, tuple[str, bool]],
    golden: dict[str, str],
    defaulted: dict[str, str],
) -> list[str]:
    added = current.keys() - golden.keys()
    problems = [f"removed: {name}" for name in sorted(golden.keys() - current.keys())]
    problems += [
        f"retyped: {name} {golden[name]} -> {current[name][0]}"
        for name in sorted(golden.keys() & current.keys())
        if current[name][0] != golden[name]
    ]
    problems += [
        f"added: {name}: {current[name][0]}"
        for name in sorted(added - defaulted.keys())
    ]
    problems += [
        f"added without a default: {name}"
        for name in sorted(added & defaulted.keys())
        if not current[name][1]
    ]
    problems += [
        f"recorded but not added: {name}" for name in sorted(defaulted.keys() - added)
    ]
    return problems


def test_the_payload_fields_match_the_option_format():
    # Only an incompatible change raises the format, and it raises both numbers
    # (rule above OPTION_FORMAT): no older format is ever readable.
    assert MIN_READABLE_FORMAT == OPTION_FORMAT, PAYLOAD_HELP.format(
        format=OPTION_FORMAT,
        next=OPTION_FORMAT + 1,
        diff=f"MIN_READABLE_FORMAT = {MIN_READABLE_FORMAT} lags behind",
    )
    golden = PAYLOAD_FIELDS.get(OPTION_FORMAT, {})
    problems = payload_problems(payload_fields(), golden, DEFAULT_RIGHT_FOR_OLDER)
    assert not problems, PAYLOAD_HELP.format(
        format=OPTION_FORMAT, next=OPTION_FORMAT + 1, diff="\n".join(problems)
    )


def test_a_payload_change_needs_a_record_or_a_new_format():
    """The check itself: each kind of change is caught, a recorded one passes."""
    golden = {"A.kept": "int"}
    added = {"A.kept": ("int", False), "A.new": ("bool", True)}
    undefaulted = {"A.kept": ("int", False), "A.new": ("bool", False)}
    why = {"A.new": "False is right for every older fetch"}

    assert payload_problems(added, golden, {}) == ["added: A.new: bool"]
    assert payload_problems(added, golden, why) == []
    assert payload_problems(undefaulted, golden, why) == [
        "added without a default: A.new"
    ]
    assert payload_problems({"A.kept": ("str", False)}, golden, {}) == [
        "retyped: A.kept int -> str"
    ]
    assert payload_problems({}, golden, {}) == ["removed: A.kept"]
    assert payload_problems({"A.kept": ("int", False)}, golden, why) == [
        "recorded but not added: A.new"
    ]


def test_every_query_field_is_part_of_its_stored_key(tmp_path):
    for kind, key, name in (
        (LegQuery, LEG_KEY, "LEG_KEY"),
        (FareQuery, FARE_KEY, "FARE_KEY"),
        (SearchSettings, SETTINGS_KEY, "SETTINGS_KEY"),
        (HourBounds, RESTRICTIONS_KEY, "RESTRICTIONS_KEY"),
    ):
        current = tuple(field.name for field in fields(kind))
        assert current == key, KEY_HELP.format(name=name)

    day = date(2027, 3, 5)
    flight_store = open_store(tmp_path, ttl=timedelta(hours=1))
    try:
        flight_store.put_leg(
            LegQuery(
                ("FRA",),
                ("BCN",),
                day,
                "out",
                HourBounds(6, 12, 8, 14),
                SearchSettings(),
            ),
            [],
        )
        flight_store.put_roundtrip(
            FareQuery(
                ("FRA",), ("BCN",), day, day + timedelta(days=2), SearchSettings()
            ),
            None,
        )
    finally:
        flight_store.close()

    connection = connect(tmp_path)
    try:
        for table, key, name in (
            ("leg_query", LEG_KEY, "LEG_KEY"),
            ("roundtrip_fetch", FARE_KEY, "FARE_KEY"),
        ):
            row = connection.execute(f"SELECT {', '.join(key)} FROM {table}").fetchone()
            stored = dict(zip(key, row, strict=True))
            assert json.loads(stored["settings"]).keys() == set(SETTINGS_KEY), (
                KEY_HELP.format(name="SETTINGS_KEY")
            )
            if "restrictions" in stored:
                assert json.loads(stored["restrictions"]).keys() == set(
                    RESTRICTIONS_KEY
                ), KEY_HELP.format(name="RESTRICTIONS_KEY")
            assert None not in stored.values(), KEY_HELP.format(name=name)
    finally:
        connection.close()
