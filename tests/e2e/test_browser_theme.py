from playwright.sync_api import expect


def test_theme_defaults_to_dark_and_can_be_changed_with_the_keyboard(page, app_url):
    page.emulate_media(color_scheme="light")
    page.goto(app_url)
    root = page.locator("html")
    switch = page.get_by_role("switch", name="Heller Modus")

    expect(root).to_have_css("color-scheme", "dark")
    expect(switch).to_have_attribute("aria-checked", "false")
    switch.focus()
    switch.press("Space")
    expect(root).to_have_css("color-scheme", "light")
    expect(switch).to_have_attribute("aria-checked", "true")

    page.reload()
    expect(root).to_have_css("color-scheme", "light")
    expect(switch).to_have_attribute("aria-checked", "true")
    switch.press("Space")
    expect(root).to_have_css("color-scheme", "dark")
    page.reload()
    expect(switch).to_have_attribute("aria-checked", "false")


def test_saved_theme_is_applied_without_loading_javascript_modules(page, app_url):
    page.add_init_script("localStorage.setItem('flight-search:theme', 'light')")
    page.route("**/assets/main.js", lambda route: route.abort())
    page.goto(app_url)

    expect(page.locator("html")).to_have_css("color-scheme", "light")


def test_theme_switch_changes_the_colour_tokens(page, app_url):
    page.goto(app_url)
    root = page.locator("html")

    expect(root).to_have_css("background-color", "rgb(12, 16, 22)")
    page.get_by_role("switch", name="Heller Modus").click()
    expect(root).to_have_css("background-color", "rgb(240, 245, 247)")


def test_invalid_saved_theme_falls_back_to_dark(page, app_url):
    page.add_init_script("localStorage.setItem('flight-search:theme', 'foo')")
    page.goto(app_url)

    expect(page.locator("html")).to_have_css("color-scheme", "dark")
    expect(page.get_by_role("switch", name="Heller Modus")).to_have_attribute(
        "aria-checked", "false"
    )


def test_theme_switch_works_when_storage_is_blocked(page, app_url):
    page.add_init_script(
        """
        const blocked = () => { throw new DOMException('blocked', 'SecurityError'); };
        Storage.prototype.getItem = blocked;
        Storage.prototype.setItem = blocked;
        """
    )
    page.goto(app_url)
    root = page.locator("html")
    switch = page.get_by_role("switch", name="Heller Modus")

    expect(root).to_have_css("color-scheme", "dark")
    switch.click()
    expect(root).to_have_css("color-scheme", "light")
    expect(switch).to_have_attribute("aria-checked", "true")
