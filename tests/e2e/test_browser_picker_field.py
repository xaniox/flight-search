"""The Vue shell of the picker as a component (design note §7, level 4).

The test mounts ``/assets/form/picker-field.js`` alone with ``createApp`` and
groups that are there from the start, as a form does that 4c mounts anew per
``:key`` after the catalogs are loaded (§6.1.2, LOG-DECISION-22). The shell
sets the picker up once after its DOM is rendered and reports the checked
values through ``update:modelValue``.
"""

from __future__ import annotations

from playwright.sync_api import Page, expect


def test_a_shell_mounted_with_groups_sets_up_its_picker(page: Page, app_url: str):
    page.goto(app_url)
    reported = page.evaluate(
        """async () => {
            const { createApp, h } = await import('/assets/vendor/vue.esm-browser.prod.js');
            const { default: PickerField } = await import('/assets/form/picker-field.js');
            const host = document.createElement('div');
            host.id = 'picker-field-fixture';
            document.body.append(host);
            const reported = [];
            const errors = [];
            const app = createApp({
                render: () => h(PickerField, {
                    name: 'fixture',
                    label: 'Fixture',
                    pickerId: 'fixture-picker',
                    labelId: 'fixture-label',
                    searchLabel: 'Suchen',
                    searchPlaceholder: 'Suchen',
                    placeholder: 'Nichts gewählt',
                    groups: [['Gruppe', [['A', 'Alpha', 'Alpha'], ['B', 'Beta', 'Beta']]]],
                    modelValue: ['B'],
                    'onUpdate:modelValue': (value) => reported.push(value),
                }),
            });
            app.config.errorHandler = (error) => errors.push(String(error));
            app.mount(host);
            await new Promise((resolve) => setTimeout(resolve));
            return { reported, errors };
        }"""
    )

    assert reported == {"reported": [["B"]], "errors": []}
    fixture = page.locator("#picker-field-fixture")
    expect(fixture.locator('input[name="fixture"]')).to_have_count(2)


def mount_picker(page: Page, groups: list) -> None:
    """Mounts a picker shell with the given groups, searchable as
    ``Fixture suchen``."""
    page.evaluate(
        """async (groups) => {
            const { createApp, h } = await import('/assets/vendor/vue.esm-browser.prod.js');
            const { default: PickerField } = await import('/assets/form/picker-field.js');
            const host = document.createElement('div');
            host.id = 'picker-field-fixture';
            document.body.append(host);
            createApp({
                render: () => h(PickerField, {
                    name: 'fixture',
                    label: 'Fixture',
                    pickerId: 'fixture-picker',
                    labelId: 'fixture-label',
                    searchLabel: 'Fixture suchen',
                    searchPlaceholder: 'Suchen',
                    placeholder: 'Nichts gewählt',
                    groups,
                }),
            }).mount(host);
            await new Promise((resolve) => setTimeout(resolve));
        }""",
        groups,
    )


def test_search_lists_an_exact_code_before_substring_matches(page: Page, app_url: str):
    # "El Alcaravan" (EYP) contains "lca" and comes first in catalog order.
    page.goto(app_url)
    mount_picker(
        page,
        [
            [
                "Flughäfen",
                [
                    ["MYP", "MYP · Mayopa Test Airport · Mayopa", "MYP"],
                    ["EYP", "EYP · El Alcaravan - Yopal Airport · Yopal", "EYP"],
                    ["LCA", "LCA · Larnaca International Airport · Larnaca", "LCA"],
                ],
            ]
        ],
    )
    picker = page.locator("#fixture-picker")
    picker.locator("summary").click()
    search = page.get_by_role("searchbox", name="Fixture suchen")

    search.fill("lca")
    rows = picker.locator(".picker-options label:visible")
    expect(rows).to_have_count(2)
    expect(rows.first).to_contain_text("LCA")

    # "Yop" starts the word Yopal but sits in the middle of "Mayopa".
    search.fill("yop")
    expect(rows).to_have_count(2)
    expect(rows.first).to_contain_text("EYP")
    expect(rows.nth(1)).to_contain_text("MYP")

    search.fill("")
    expect(rows.first).to_contain_text("MYP")


def test_search_normalises_the_rows_once_and_moves_them_only_on_a_new_order(
    page: Page, app_url: str
):
    # Review fix F-4bfeaf57 (design note §5.2): a keystroke normalises only
    # the query, and rows already in order stay where they are.
    page.goto(app_url)
    mount_picker(
        page,
        [
            [
                "Flughäfen",
                [[code, f"{code} · Airport {code}", code] for code in "ABCDEF"],
            ]
        ],
    )
    page.locator("#fixture-picker summary").click()
    page.evaluate(
        """() => {
            window.pickerCalls = { normalize: 0, insertBefore: 0 };
            const normalize = String.prototype.normalize;
            String.prototype.normalize = function (...args) {
                window.pickerCalls.normalize += 1;
                return normalize.apply(this, args);
            };
            const insertBefore = Node.prototype.insertBefore;
            Node.prototype.insertBefore = function (...args) {
                window.pickerCalls.insertBefore += 1;
                return insertBefore.apply(this, args);
            };
        }"""
    )
    search = page.get_by_role("searchbox", name="Fixture suchen")

    search.fill("airport")

    calls = page.evaluate("window.pickerCalls")
    assert calls == {"normalize": 1, "insertBefore": 0}
    expect(page.locator("#fixture-picker .picker-options label:visible")).to_have_count(
        5
    )
