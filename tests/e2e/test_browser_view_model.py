"""The pure derivations of the result area in ``/assets/view-model.js``.

The tests import the module inside a page of the running app and call it
through ``page.evaluate`` (design note §7, level 3).

Sorting (slice 2, design note §5.1): every row carries the sort keys the
backend delivers, ``row.keys = { price, travel, stops }``, and ``row.rank``,
the ranking of the search core. ``sort`` is ``{ key, ascending }`` with ``key``
one of ``'price' | 'travel' | 'stops'``. Rows are ordered by ``keys[key]`` in
the direction of ``ascending``; a tie goes to the lower price, then to the
lower ``rank`` (LOG-DECISION-43), whatever the direction.
"""

from __future__ import annotations

import pytest
from playwright.sync_api import Page


def evaluate(page: Page, app_url: str, body: str, arg=None):
    page.goto(app_url)
    return page.evaluate(
        f"""async (arg) => {{
            const vm = await import('/assets/view-model.js');
            {body}
        }}""",
        arg,
    )


def row(id, city, price, travel, stops, rank):
    return {
        "id": id,
        "cityKey": city,
        "city": city,
        "country": "XX",
        "price": price,
        "keys": {"price": price, "travel": travel, "stops": stops},
        "rank": rank,
    }


ROWS = [
    row("a", "LIS", 100, 300, 2, 0),
    row("b", "LIS", 150, 120, 0, 1),
    row("c", "LIS", 120, 350, 1, 2),
]


@pytest.mark.parametrize(
    ("key", "ascending", "order"),
    [
        ("price", True, ["a", "c", "b"]),
        ("price", False, ["b", "c", "a"]),
        ("travel", True, ["b", "a", "c"]),
        ("travel", False, ["c", "a", "b"]),
        ("stops", True, ["b", "c", "a"]),
        ("stops", False, ["a", "c", "b"]),
    ],
)
def test_rows_sort_by_the_chosen_key_in_either_direction(
    page: Page, app_url: str, key: str, ascending: bool, order: list[str]
):
    """LOG-REQUIREMENT-12, LOG-REQUIREMENT-15: price, travel time and stops,
    each in both directions."""
    groups = evaluate(
        page,
        app_url,
        "return vm.cityGroups(arg.rows, arg.sort);",
        {"rows": ROWS, "sort": {"key": key, "ascending": ascending}},
    )

    [group] = groups
    assert [item["id"] for item in group["rows"]] == order


@pytest.mark.parametrize("ascending", [True, False])
def test_a_tie_goes_to_the_lower_price_then_to_the_lower_rank(
    page: Page, app_url: str, ascending: bool
):
    rows = [
        row("dear", "LIS", 130, 200, 1, 0),
        row("late", "LIS", 90, 200, 1, 2),
        row("early", "LIS", 90, 200, 1, 1),
    ]
    groups = evaluate(
        page,
        app_url,
        "return vm.cityGroups(arg.rows, arg.sort);",
        {"rows": rows, "sort": {"key": "stops", "ascending": ascending}},
    )

    [group] = groups
    assert [item["id"] for item in group["rows"]] == ["early", "late", "dear"]


def test_equal_prices_keep_the_rank_order_in_both_price_directions(
    page: Page, app_url: str
):
    rows = [row("second", "LIS", 90, 100, 0, 1), row("first", "LIS", 90, 300, 2, 0)]
    orders = evaluate(
        page,
        app_url,
        """return [true, false].map((ascending) =>
            vm.cityGroups(arg, { key: 'price', ascending })[0].rows.map((r) => r.id));""",
        rows,
    )

    assert orders == [["first", "second"], ["first", "second"]]


def test_cities_follow_their_first_row_under_the_stops_sort(page: Page, app_url: str):
    rows = [
        row("lis-one-stop", "LIS", 80, 200, 1, 0),
        row("fco-direct", "FCO", 200, 150, 0, 1),
        row("lis-two-stops", "LIS", 70, 300, 2, 2),
    ]
    groups = evaluate(
        page,
        app_url,
        "return vm.cityGroups(arg, { key: 'stops', ascending: true });",
        rows,
    )

    assert [group["key"] for group in groups] == ["FCO", "LIS"]
    assert [item["id"] for item in groups[1]["rows"]] == [
        "lis-one-stop",
        "lis-two-stops",
    ]


def test_pair_rows_take_keys_and_rank_from_the_backend(page: Page, app_url: str):
    pair = {
        "id": "p1",
        "city": "Lisbon",
        "country": "PT",
        "city_key": "LIS",
        "total": 160,
        "keys": {"price": 160, "travel": 500, "stops": 3},
        "rank": 4,
        "outbound": {"duration": 1, "stops": 0, "price": 1},
        "return": {"duration": 1, "stops": 0, "price": 1},
    }
    [result] = evaluate(page, app_url, "return vm.pairRows(arg);", [pair])

    assert result["keys"] == {"price": 160, "travel": 500, "stops": 3}
    assert result["rank"] == 4
    assert result["price"] == 160


def outbound_choices(keys):
    return {
        "options": {
            "out-1": {
                "price": 100,
                "duration": 200,
                "stops": 1,
                "arrival_utc": 1000,
                "keys": keys,
                "rank": 3,
            },
            "ret-1": {"price": 40, "duration": 400, "stops": 2, "departure_utc": 2000},
            "ret-2": {"price": 90, "duration": 100, "stops": 0, "departure_utc": 3000},
        },
        "outbound_groups": [
            {
                "city_key": "LIS",
                "city": "Lisbon",
                "country": "PT",
                "date": "2026-12-04",
                "options": ["out-1"],
            }
        ],
        "returns_by_outbound": {
            "out-1": [
                {
                    "id": "ret-1",
                    "date": "2026-12-06",
                    "keys": {"price": 411, "travel": 622, "stops": 4},
                    "rank": 9,
                    "stay_minutes": 60,
                },
                {
                    "id": "ret-2",
                    "date": "2026-12-06",
                    "keys": {"price": 433, "travel": 344, "stops": 2},
                    "rank": 8,
                    "stay_minutes": 180,
                },
            ]
        },
    }


def test_outbound_rows_take_keys_and_rank_from_the_backend(page: Page, app_url: str):
    """LOG-DECISION-19: the backend computes the keys of a ``Hinflug zuerst``
    row; the browser does not recompute them from the return flights."""
    keys = {"price": 777, "travel": 888, "stops": 9}
    [result] = evaluate(
        page, app_url, "return vm.outboundRows(arg);", outbound_choices(keys)
    )

    assert result["keys"] == keys
    assert result["rank"] == 3
    assert result["price"] == 777


def test_an_outbound_without_keys_has_no_row(page: Page, app_url: str):
    rows = evaluate(
        page, app_url, "return vm.outboundRows(arg);", outbound_choices(None)
    )

    assert rows == []


@pytest.mark.parametrize(
    ("key", "ascending", "order"),
    [
        ("stops", True, ["ret-2", "ret-1"]),
        ("stops", False, ["ret-1", "ret-2"]),
        ("travel", False, ["ret-1", "ret-2"]),
    ],
)
def test_return_entries_sort_by_keys_supplied_by_the_backend(
    page: Page, app_url: str, key: str, ascending: bool, order: list[str]
):
    """LOG-DECISION-86: use the backend keys, rank and stay for each return."""
    result = evaluate(
        page,
        app_url,
        """const [row] = vm.outboundRows(arg.choices);
        return vm.returnEntries(row, arg.sort);""",
        {
            "choices": outbound_choices({"price": 140, "travel": 300, "stops": 1}),
            "sort": {"key": key, "ascending": ascending},
        },
    )

    assert result["cheapest"] == 40
    entries = result["entries"]
    assert [entry["id"] for entry in entries] == order
    by_id = {entry["id"]: entry for entry in entries}
    assert by_id["ret-1"]["keys"] == {"price": 411, "travel": 622, "stops": 4}
    assert by_id["ret-2"]["keys"] == {"price": 433, "travel": 344, "stops": 2}
    assert by_id["ret-1"]["rank"] == 9
    assert by_id["ret-2"]["stay_minutes"] == 180
    assert by_id["ret-2"]["date"] == "2026-12-06"


@pytest.mark.parametrize(
    ("city_rows", "selected"),
    [
        (["slow", "fast", "selected"], "selected"),
        (["slow", "fast"], "fast"),
        ([], "fastest-overall"),
    ],
    ids=["id-still-exists", "best-in-same-city", "best-overall"],
)
def test_kept_selection_follows_the_current_sort(
    page: Page, app_url: str, city_rows: list[str], selected: str
):
    actual = evaluate(
        page,
        app_url,
        """const previous = arg.previous;
        const rows = [
            ...arg.others,
            ...previous.filter((row) => arg.cityRows.includes(row.id)),
        ];
        return vm.keptSelection(rows, previous, 'selected', {
            key: 'travel', ascending: true,
        });""",
        {
            "previous": [
                row("slow", "LIS", 90, 300, 0, 0),
                row("fast", "LIS", 180, 180, 0, 1),
                row("selected", "LIS", 130, 240, 0, 2),
            ],
            "others": [
                row("cheapest-overall", "FCO", 80, 220, 0, 3),
                row("fastest-overall", "FCO", 200, 120, 0, 4),
            ],
            "cityRows": city_rows,
        },
    )

    assert actual == selected


def test_oneway_rows_keep_city_details_and_backend_rank_for_tied_prices(
    page: Page, app_url: str
):
    keys = {"price": 100, "travel": 120, "stops": 0}
    day = "2027-03-05"
    options = {"rome": {"destination": "FCO"}, "lisbon": {"destination": "LIS"}}
    data = {
        "options": options,
        "cities": [
            {
                "key": "FCO",
                "name": "Rome",
                "country": "IT",
                "rows": [{"id": "rome", "date": day, "keys": keys, "rank": 1}],
            },
            {
                "key": "LIS",
                "name": "Lisbon",
                "country": "PT",
                "rows": [{"id": "lisbon", "date": day, "keys": keys, "rank": 0}],
            },
        ],
    }
    rows = evaluate(
        page,
        app_url,
        """return vm.onewayRows(arg).sort(vm.resultOrder({key: 'price', ascending: true}));""",
        data,
    )
    assert [row["id"] for row in rows] == ["lisbon", "rome"]
    assert rows[0] == {
        "id": "lisbon",
        "date": day,
        "keys": keys,
        "rank": 0,
        "option": options["lisbon"],
        "city": "Lisbon",
        "country": "PT",
        "cityKey": "LIS",
        "price": 100,
    }


# Price matrix (slice 6, design note §5.1 and §7 level 3): the rows of one
# origin, the cheapest destination first, ties by name; destinations without a
# price only on request; the top 15 unless all are shown; 14 dates per page.


def oneway_matrix(prices: dict[str, list[float | None]]) -> dict:
    days = 30
    cells = {}
    for key, found in prices.items():
        row = [["empty"] for _ in range(days)]
        for day, price in enumerate(found):
            if price is not None:
                row[day] = ["found", price]
        cells[key] = row
    return {
        "origins": ["FRA"],
        "axis": {"depart": [f"2027-03-{day + 1:02d}" for day in range(days)]},
        "cities": [{"key": key, "name": key, "rows": []} for key in prices],
        "matrix": {"FRA": cells},
    }


def test_matrix_rows_put_the_cheapest_destination_first_and_hide_empty_ones(
    page: Page, app_url: str
):
    prices = {f"C{index:02d}": [None, 200.0 - index] for index in range(16)}
    prices["TIE"] = [190.0]  # the same minimum as C10, ordered by name
    prices["NONE"] = [None]
    data = oneway_matrix(prices)
    rows = evaluate(
        page,
        app_url,
        """return [false, true].map((showEmpty) =>
            vm.matrixRows(arg, 'FRA', { showEmpty }).map((row) =>
                [row.key, row.minimum]));""",
        data,
    )

    hidden, shown = rows
    expected = [f"C{index:02d}" for index in range(15, 10, -1)]
    assert [key for key, _ in hidden[:6]] == [*expected, "C10"]
    assert hidden[6][0] == "TIE"
    assert len(hidden) == 17
    assert [key for key, _ in shown] == [key for key, _ in hidden] + ["NONE"]
    assert shown[-1][1] == float("inf")


def test_visible_matrix_rows_show_the_top_15_and_one_page_of_dates(
    page: Page, app_url: str
):
    prices = {f"C{index:02d}": [100.0 + index] * 30 for index in range(16)}
    data = oneway_matrix(prices)
    result = evaluate(
        page,
        app_url,
        """const rows = vm.matrixRows(arg, 'FRA', { showEmpty: false });
        return [false, true].map((showAll) => ({
            dates: vm.matrixDates(arg.axis.depart, 1),
            rows: vm.visibleMatrixRows(rows, { page: 1, showAll }).map(
                (row) => [row.key, row.cells.length, row.cells[0]]),
        }));""",
        data,
    )

    preview, everything = result
    assert preview["dates"] == [f"2027-03-{day:02d}" for day in range(15, 29)]
    assert [key for key, *_ in preview["rows"]] == [
        f"C{index:02d}" for index in range(15)
    ]
    assert all(length == 14 for _, length, _ in preview["rows"])
    assert preview["rows"][0][2] == ["found", 100.0]
    assert len(everything["rows"]) == 16


def roundtrip_matrix() -> dict:
    """Two outbound days, three return days; Friday allows Sunday and Monday."""
    days = ["2027-03-05", "2027-03-06", "2027-03-07", "2027-03-08"]
    return {
        "type": "roundtrip",
        "origins": ["FRA"],
        "axis": {
            "depart": days,
            "ret": days,
            "return_columns": [[2, 3], [3], [], []],
        },
        "cities": [
            {"key": "LIS", "name": "Lisbon", "rows": []},
            {"key": "FCO", "name": "Rome", "rows": []},
        ],
        "matrix": {
            "FRA": {
                "overview": {
                    "LIS": [
                        ["estimate", 90.0, {"return": 2, "alternatives": []}],
                        ["empty"],
                        ["excluded"],
                        ["excluded"],
                    ],
                    "FCO": [
                        ["found", 120.0, {"return": 2, "alternatives": [3]}],
                        ["failed"],
                        ["excluded"],
                        ["excluded"],
                    ],
                },
                "pairs": {
                    "LIS": [{"2": ["estimate", 90.0]}, {}, {}, {}],
                    "FCO": [
                        {"2": ["found", 120.0], "3": ["estimate", 130.0]},
                        {"3": ["failed"]},
                        {},
                        {},
                    ],
                },
            }
        },
    }


def test_roundtrip_matrix_rows_rank_cities_by_confirmed_or_estimated_price(
    page: Page, app_url: str
):
    rows = evaluate(
        page,
        app_url,
        """return vm.matrixRows(arg, 'FRA', { variant: 'overview', showEmpty: false })
            .map((row) => [row.key, row.minimum]);""",
        roundtrip_matrix(),
    )

    assert rows == [["LIS", 90.0], ["FCO", 120.0]]


def test_date_pair_rows_fill_each_return_day_of_the_chosen_city(
    page: Page, app_url: str
):
    rows = evaluate(
        page,
        app_url,
        """const view = { variant: 'pairs', city: 'FCO', showEmpty: true,
            showAll: false, page: 0 };
        return vm.visibleMatrixRows(vm.matrixRows(arg, 'FRA', view), view)
            .map((row) => [row.key, row.cells]);""",
        roundtrip_matrix(),
    )

    assert rows == [
        [
            "2027-03-05",
            [["excluded"], ["excluded"], ["found", 120.0], ["estimate", 130.0]],
        ],
        ["2027-03-06", [["excluded"], ["excluded"], ["excluded"], ["failed"]]],
    ]


def test_an_overview_cell_reads_its_return_days_from_the_pair_cells(
    page: Page, app_url: str
):
    """LOG-DECISION-187: the overview names columns, the pairs hold the cells."""
    result = evaluate(
        page,
        app_url,
        """return [
            vm.overviewReturns(arg, 'FRA', 'FCO', '2027-03-05'),
            vm.overviewReturns(arg, 'FRA', 'FCO', '2027-03-06'),
        ];""",
        roundtrip_matrix(),
    )

    assert result == [
        {
            "day": "2027-03-07",
            "alternatives": [{"day": "2027-03-08", "cell": ["estimate", 130.0]}],
        },
        None,
    ]


def test_date_pairs_show_every_departure_day_without_a_price_filter(
    page: Page, app_url: str
):
    """plan-oneway.md: only destinations hide without a hit; the date pairs of
    a city keep each departure day, also one whose fetch failed."""
    keys = evaluate(
        page,
        app_url,
        """const view = { variant: 'pairs', city: 'FCO', showEmpty: false };
        return vm.matrixRows(arg, 'FRA', view).map((row) => row.key);""",
        roundtrip_matrix(),
    )

    assert keys == ["2027-03-05", "2027-03-06"]
