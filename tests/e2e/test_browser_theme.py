from page_helpers import open_app, token_colour
from playwright.sync_api import expect


def test_theme_defaults_to_dark_and_can_be_changed_with_the_keyboard(page, app_url):
    """The switch changes the background, and the choice survives a reload."""
    page.emulate_media(color_scheme="light")
    open_app(page, app_url)
    root = page.locator("html")
    switch = page.get_by_role("switch", name="Light mode")

    expect(root).to_have_css("color-scheme", "dark")
    expect(switch).to_have_attribute("aria-checked", "false")
    dark = token_colour(page, "--bg")
    expect(root).to_have_css("background-color", dark)
    switch.focus()
    switch.press("Space")
    expect(root).to_have_css("color-scheme", "light")
    expect(root).not_to_have_css("background-color", dark)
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
