"""A real one-way run supplies the browser matrix alongside its result list."""

import re

import pytest
from fake_flights import fake_detail_results
from playwright.sync_api import Page, expect

from flight_search import fli_api


@pytest.mark.parametrize("app_url", [{"home": ("FRA", "BCN")}], indirect=True)
def test_oneway_matrix_pages_and_changes_origin_without_filtering_the_list(
    page: Page, app_url: str, monkeypatch
):
    def fetch(origins, destinations, *args, **kwargs):
        return fake_detail_results(
            tuple(origin for origin in origins if origin == "FRA"),
            destinations,
            *args,
            **kwargs,
        )

    monkeypatch.setattr(fli_api, "detail_results", fetch)
    page.goto(app_url)
    submit = page.get_by_role("button", name="Search flights")
    expect(submit).to_be_enabled()
    page.get_by_text("One-way", exact=True).click()
    submit.click()

    results = page.locator("#results")
    cards = results.locator(".trip:visible")
    expect(cards.first).to_be_visible(timeout=5_000)
    list_before = cards.all_inner_texts()

    matrix = page.get_by_role("table", name="Price matrix")
    expect(matrix).to_be_visible(timeout=3_000)
    headers = matrix.get_by_role("columnheader")
    expect(headers).to_have_count(15)
    first_date_page = headers.all_inner_texts()[1:]
    page.get_by_role("button", name=re.compile(r"Next")).click()
    expect(headers).to_have_count(4)
    assert not set(first_date_page) & set(headers.all_inner_texts()[1:])

    page.get_by_label("Departure airport").select_option("FRA")
    rome = matrix.get_by_role("row").filter(has_text="Rome")
    expect(rome).to_be_visible()
    page.get_by_label("Departure airport").select_option("BCN")
    expect(rome).to_have_count(0)
    page.get_by_role("checkbox", name="Show destinations without flights").check()
    expect(rome).to_be_visible()
    assert cards.all_inner_texts() == list_before


def add_destinations(route, count: int) -> None:
    """Answer the run's snapshot with ``count`` more priced destinations."""
    response = route.fetch()
    body = response.json()
    result = body.get("result") or {}
    if "matrix" in result:
        for index in range(count):
            key = f"X{index:02d}"
            result["cities"].append(
                {"key": key, "name": f"Extra {index:02d}", "country": "XX"}
                | {"best": None, "rank": 99, "rows": []}
            )
            for cells in result["matrix"].values():
                cells[key] = [
                    ["found", 500.0 + index] for _ in result["axis"]["depart"]
                ]
    route.fulfill(response=response, json=body)


def test_oneway_matrix_shows_the_top_15_destinations_until_all_are_requested(
    page: Page, app_url: str
):
    page.route(
        re.compile(r".*/api/searches/[^/]+$"), lambda route: add_destinations(route, 16)
    )
    page.goto(app_url)
    submit = page.get_by_role("button", name="Search flights")
    expect(submit).to_be_enabled()
    page.get_by_text("One-way", exact=True).click()
    submit.click()

    matrix = page.get_by_role("table", name="Price matrix")
    expect(matrix).to_be_visible(timeout=5_000)
    city_rows = matrix.locator("tbody tr")
    expect(city_rows).to_have_count(15)
    expect(matrix.get_by_text("Extra 15")).to_have_count(0)
    show_all = page.get_by_role(
        "button", name=re.compile(r"^Show all \d+ destinations$")
    )
    total = int(re.search(r"\d+", show_all.inner_text()).group())
    assert total > 16
    show_all.click()
    expect(city_rows).to_have_count(total)
    expect(city_rows.last).to_contain_text("Extra 15")
    page.get_by_role("button", name="Show 15 destinations", exact=True).click()
    expect(city_rows).to_have_count(15)


def token(page: Page, name: str) -> str:
    """Resolve the colour token ``name`` of the current theme to ``rgb(…)``."""
    return page.evaluate(
        """name => {
            const probe = document.createElement('div');
            probe.style.backgroundColor = `var(${name})`;
            document.body.append(probe);
            const colour = getComputedStyle(probe).backgroundColor;
            probe.remove();
            return colour;
        }""",
        name,
    )


def assert_select_looks_like_a_field(page: Page, select) -> None:
    """A select is a field of the app with the pickers' chevron, not the native arrow."""
    expect(select).to_have_css("border-radius", "6px")
    expect(select).to_have_css("background-color", token(page, "--bg"))
    expect(select).to_have_css("border-top-color", token(page, "--line"))
    expect(select).to_have_css("color", token(page, "--text"))
    expect(select).to_have_css("appearance", "none")
    expect(select).to_have_css("padding-right", "27px")
    chevron = select.evaluate(
        """el => {
            const after = getComputedStyle(el.parentElement, '::after');
            return [after.content, after.color, after.right, after.position];
        }"""
    )
    assert chevron == ['"⌄"', token(page, "--muted"), "9px", "absolute"], chevron
    # The chevron's box covers the select's box vertically, so the glyph is
    # centred on the field (LOG-REQUIREMENT-38).
    vertical = select.evaluate(
        """el => {
            const after = getComputedStyle(el.parentElement, '::after');
            const label = el.parentElement.getBoundingClientRect();
            const field = el.getBoundingClientRect();
            return {
                bottom: after.bottom,
                height: after.height,
                field: getComputedStyle(el).height,
                gap: label.bottom - field.bottom,
                align: after.alignItems,
                display: after.display,
            };
        }"""
    )
    assert vertical["bottom"] == "0px", vertical
    assert vertical["height"] == vertical["field"], vertical
    assert vertical["gap"] == 0, vertical
    assert vertical["display"] == "flex", vertical
    assert vertical["align"] == "center", vertical


def checkbox_look(checkbox) -> dict:
    return checkbox.evaluate(
        """el => {
            const style = getComputedStyle(el);
            const mark = getComputedStyle(el, '::before');
            return {
                appearance: style.appearance,
                background: style.backgroundColor,
                border: style.borderTopColor,
                radius: style.borderRadius,
                size: [el.offsetWidth, el.offsetHeight],
                mark: mark.backgroundColor,
                markShown: mark.transform !== 'matrix(0, 0, 0, 0, 0, 0)',
            };
        }"""
    )


def assert_checkbox_looks_like_the_app(page: Page, checkbox) -> None:
    """A checkbox is drawn with the app's field and primary tokens."""
    checked = checkbox.is_checked()
    look = checkbox_look(checkbox)
    assert look["appearance"] == "none", look
    assert look["radius"] == "4px", look
    assert look["size"] == [18, 18], look
    assert look["mark"] == token(page, "--primary-text"), look
    if checked:
        assert look["background"] == token(page, "--blue"), look
        assert look["border"] == token(page, "--blue"), look
    else:
        assert look["background"] == token(page, "--bg"), look
        assert look["border"] == token(page, "--line"), look
    assert look["markShown"] == checked, look


def assert_matrix_controls_look_like_the_app(page: Page) -> None:
    """Checkbox, select and buttons of the matrix carry the app's styling."""
    checkbox = page.get_by_role("checkbox", name="Show destinations without flights")
    box = checkbox.bounding_box()
    assert box["width"] <= 24 and box["height"] <= 24, box
    label = page.locator(".matrix-controls label").filter(has=checkbox)
    text_row = label.bounding_box()
    assert text_row["height"] <= 44, text_row
    text_left = label.evaluate(
        """el => {
            const range = document.createRange();
            range.selectNodeContents(el);
            range.setStartAfter(el.querySelector('input'));
            return range.getBoundingClientRect().left;
        }"""
    )
    assert text_left >= box["x"] + box["width"], (text_left, box)
    assert_checkbox_looks_like_the_app(page, checkbox)
    checkbox.check()
    assert_checkbox_looks_like_the_app(page, checkbox)
    checkbox.uncheck()

    origin = page.get_by_label("Departure airport")
    assert_select_looks_like_a_field(page, origin)
    origin.focus()
    page.keyboard.press("Tab")
    expect(checkbox).to_be_focused()
    expect(checkbox).to_have_css("outline-style", "solid")
    expect(checkbox).to_have_css("outline-color", token(page, "--blue"))

    back = page.get_by_role("button", name="Back", exact=True)
    more = page.get_by_role("button", name="Next", exact=True)
    show_all = page.get_by_role(
        "button", name=re.compile(r"^Show all \d+ destinations$")
    )
    for button in (back, more, show_all):
        expect(button).to_have_css("border-radius", "7px")
        expect(button).to_have_css("background-color", token(page, "--raised"))
        expect(button).to_have_css("border-top-color", token(page, "--line"))
    expect(back).to_be_disabled()
    expect(back).to_have_css("opacity", "0.65")
    expect(more).to_have_css("opacity", "1")


def test_oneway_matrix_controls_look_like_the_app_in_both_themes(
    page: Page, app_url: str
):
    page.route(
        re.compile(r".*/api/searches/[^/]+$"), lambda route: add_destinations(route, 16)
    )
    page.goto(app_url)
    submit = page.get_by_role("button", name="Search flights")
    expect(submit).to_be_enabled()
    page.get_by_text("One-way", exact=True).click()
    submit.click()
    expect(page.get_by_role("table", name="Price matrix")).to_be_visible(timeout=5_000)

    page.get_by_text("More search filters", exact=True).click()
    codeshares = page.get_by_role("checkbox", name="Allow codeshares")

    assert_matrix_controls_look_like_the_app(page)
    assert_checkbox_looks_like_the_app(page, codeshares)
    page.get_by_role("switch", name="Light mode").click()
    expect(page.locator("html")).to_have_css("color-scheme", "light")
    assert_matrix_controls_look_like_the_app(page)
    assert_checkbox_looks_like_the_app(page, codeshares)


def tick_stands_out(checkbox) -> bool:
    """Whether the checked box shows a tick in a colour other than the box's."""
    checkbox.check()
    look = checkbox_look(checkbox)
    checkbox.uncheck()
    return look["markShown"] and look["mark"] != look["background"]


def test_checkboxes_show_their_state_in_forced_colors(page: Page, app_url: str):
    """review:F-d99c2ba5: a contrast theme still tells checked from unchecked."""
    page.emulate_media(forced_colors="active")
    page.route(
        re.compile(r".*/api/searches/[^/]+$"), lambda route: add_destinations(route, 16)
    )
    page.goto(app_url)
    submit = page.get_by_role("button", name="Search flights")
    expect(submit).to_be_enabled()
    page.get_by_text("One-way", exact=True).click()
    submit.click()
    expect(page.get_by_role("table", name="Price matrix")).to_be_visible(timeout=5_000)
    page.get_by_text("More search filters", exact=True).click()

    for name in ("Show destinations without flights", "Allow codeshares"):
        checkbox = page.get_by_role("checkbox", name=name)
        assert tick_stands_out(checkbox), (name, checkbox_look(checkbox))
