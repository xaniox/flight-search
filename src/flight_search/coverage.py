"""Interpret planned and completed fetches for price matrix cells."""


def cell_state(
    *, allowed: bool, price: float | None, failed: bool, estimate: float | None = None
) -> str:
    """Known prices take precedence over a failure fetching other options."""
    if not allowed:
        return "excluded"
    if price is not None:
        return "found"
    if estimate is not None:
        return "estimate"
    return "failed" if failed else "empty"
