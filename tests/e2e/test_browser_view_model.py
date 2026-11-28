import pytest
from playwright.sync_api import Page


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
    page.goto(app_url)
    actual = page.evaluate(
        """async (cityRows) => {
            const { keptSelection } = await import('/assets/view-model.js');
            const previous = [
                { id: 'slow', cityKey: 'LIS', price: 90, travel: 300 },
                { id: 'fast', cityKey: 'LIS', price: 180, travel: 180 },
                { id: 'selected', cityKey: 'LIS', price: 130, travel: 240 },
            ];
            const rows = [
                { id: 'cheapest-overall', cityKey: 'FCO', price: 80, travel: 220 },
                { id: 'fastest-overall', cityKey: 'FCO', price: 200, travel: 120 },
                ...previous.filter((row) => cityRows.includes(row.id)),
            ];
            return keptSelection(rows, previous, 'selected', {
                key: 'travel', ascending: true,
            });
        }""",
        city_rows,
    )

    assert actual == selected
