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
