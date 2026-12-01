"""Interpret planned and completed fetches for price matrix cells."""


def cell_state(*, allowed: bool, price: float | None, failed: bool) -> str:
    """A found price takes precedence over a failure fetching other options."""
    if not allowed:
        return "excluded"
    if price is not None:
        return "found"
    return "failed" if failed else "empty"
