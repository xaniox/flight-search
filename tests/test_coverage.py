"""The fixed order of the price matrix cell states (design note §7, level 1)."""

import pytest

from flight_search.coverage import cell_state


@pytest.mark.parametrize(
    ("allowed", "price", "failed", "state"),
    [
        (False, 51.0, True, "excluded"),
        (False, None, False, "excluded"),
        (True, 51.0, True, "found"),
        (True, None, True, "failed"),
        (True, None, False, "empty"),
    ],
)
def test_cell_state_follows_its_fixed_order(allowed, price, failed, state):
    assert cell_state(allowed=allowed, price=price, failed=failed) == state


@pytest.mark.parametrize(
    ("price", "estimate", "failed", "state"),
    [
        (80.0, 70.0, True, "found"),
        (None, 70.0, True, "estimate"),
        (None, None, True, "failed"),
    ],
)
def test_an_estimate_ranks_below_a_checked_price_and_above_a_failure(
    price, estimate, failed, state
):
    assert (
        cell_state(allowed=True, price=price, estimate=estimate, failed=failed) == state
    )
