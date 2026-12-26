"""Tests wait for conditions, patch public names and find elements by role.

AGENTS.md wants a rule a tool can check reliably to be checked by a tool. Ruff
checks private attribute access in tests (SLF001; a remaining one carries
``# noqa: SLF001`` with its reason, and RUF100 reports it once it is no longer
needed); Ruff has no rule for the forms below, so this file scans the test code
with ``ast``:

- fixed wait, in ``tests/``: ``time.sleep``, ``from time import sleep`` and
  any ``.wait_for_timeout(...)`` call.
- private patch, in ``tests/``: ``setattr``/``delattr`` (builtin and
  ``monkeypatch``), ``patch``, ``mock.patch`` and ``patch.object`` on a private
  name given as a string, ``(module, "_name")`` or ``("package._module.name")``;
  the string form Ruff's SLF001 does not see.
- class locator, in ``tests/e2e/``: a Playwright selector that selects by a
  CSS class (``.price-matrix``, ``section.returns-col``), passed as a literal
  or f-string to ``locator``, ``query_selector(_all)``, ``wait_for_selector``,
  ``eval_on_selector(_all)``, ``frame_locator`` or a Page or Frame shortcut
  that takes a selector first (``click``, ``is_visible`` ...). Element names
  (``summary``), ids (``#results``), attributes (``[name=x]``) and the
  ``get_by_*`` locators do not count; neither does a selector the call gets
  through a variable.

``PENDING`` lists the files that still break a rule, each with its reason. A
file leaves the list once its test area is rebuilt; every other file, and
every new one, is checked from now on.
"""

from __future__ import annotations

import ast
import re
from collections import Counter
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent

SELECTOR_METHODS = frozenset(
    {
        "locator",
        "query_selector",
        "query_selector_all",
        "wait_for_selector",
        "eval_on_selector",
        "eval_on_selector_all",
        "frame_locator",
        # Page and Frame shortcuts that take a selector first; fill, press,
        # type and select_option are left out, their Locator form takes a text.
        "click",
        "dblclick",
        "hover",
        "tap",
        "check",
        "uncheck",
        "focus",
        "is_visible",
        "is_hidden",
        "is_checked",
        "is_enabled",
        "is_disabled",
        "is_editable",
        "text_content",
        "inner_text",
        "inner_html",
        "input_value",
        "get_attribute",
        "dispatch_event",
    }
)
# Parts of a selector that may hold a dot without naming a class.
NOT_A_CLASS = re.compile(r"\[[^\]]*\]|\"[^\"]*\"|'[^']*'")
CLASS = re.compile(r"\.-?[A-Za-z_]")

# Why a file is still on the list; it leaves once its area is rebuilt.
POLLS_STATE = "polls the run state with a fixed pause between requests"
POLLS_ROUTE = "polls for a held request with a fixed pause"
CLASS_SELECTORS = "finds elements by CSS class instead of role, label or text"

PENDING: dict[str, dict[str, str]] = {
    "fixed wait": {
        "tests/e2e/test_browser_deep_search.py": (
            "waits a fixed time after a cancel and polls with fixed pauses"
        ),
        "tests/e2e/test_browser_destination_airports.py": POLLS_STATE,
        "tests/e2e/test_browser_field_errors.py": POLLS_ROUTE,
        "tests/e2e/test_browser_request_estimate.py": POLLS_ROUTE,
        "tests/e2e/test_browser_stale_prices.py": POLLS_STATE,
        "tests/e2e/test_browser_time_field.py": (
            "waits a fixed time to show a scroll jump does not come back"
        ),
        "tests/test_oneway_cli.py": (
            "slows each fake request so an interrupt lands during the run"
        ),
        "tests/test_store_runs.py": (
            "delays the store close to catch a job that reports its end early"
        ),
        "tests/test_web.py": POLLS_STATE,
        "tests/test_web_deep_search.py": POLLS_STATE,
        "tests/test_web_market_compare.py": POLLS_STATE,
        "tests/test_web_market_history.py": POLLS_STATE,
    },
    "private patch": {
        "tests/test_fallback_web.py": "patches web._oneway_warnings to fail",
        "tests/test_fli_api.py": (
            "patches fli_api._search_results and fli internals at the fli boundary"
        ),
        "tests/test_leg_fallbacks.py": "wraps the private lock of fallback_chain",
        "tests/test_settings_file.py": "patches cli._run_roundtrip",
    },
    "class locator": {
        "tests/e2e/outbound_first_page.py": CLASS_SELECTORS,
        "tests/e2e/picker_controls.py": CLASS_SELECTORS,
        "tests/e2e/test_browser_deep_search.py": CLASS_SELECTORS,
        "tests/e2e/test_browser_destination_airports.py": CLASS_SELECTORS,
        "tests/e2e/test_browser_field_errors.py": CLASS_SELECTORS,
        "tests/e2e/test_browser_flight_cards.py": CLASS_SELECTORS,
        "tests/e2e/test_browser_input.py": CLASS_SELECTORS,
        "tests/e2e/test_browser_market_compare.py": CLASS_SELECTORS,
        "tests/e2e/test_browser_matrix_possible_days.py": CLASS_SELECTORS,
        "tests/e2e/test_browser_menu.py": CLASS_SELECTORS,
        "tests/e2e/test_browser_oneway_matrix.py": CLASS_SELECTORS,
        "tests/e2e/test_browser_oneway_results.py": CLASS_SELECTORS,
        "tests/e2e/test_browser_outbound_first.py": CLASS_SELECTORS,
        "tests/e2e/test_browser_outbound_first_narrow.py": CLASS_SELECTORS,
        "tests/e2e/test_browser_pair_combinations.py": CLASS_SELECTORS,
        "tests/e2e/test_browser_picker.py": CLASS_SELECTORS,
        "tests/e2e/test_browser_request_estimate.py": CLASS_SELECTORS,
        "tests/e2e/test_browser_result_folds.py": CLASS_SELECTORS,
        "tests/e2e/test_browser_roundtrip_matrix.py": CLASS_SELECTORS,
        "tests/e2e/test_browser_search.py": CLASS_SELECTORS,
        "tests/e2e/test_browser_search_link.py": CLASS_SELECTORS,
        "tests/e2e/test_browser_search_modes.py": CLASS_SELECTORS,
        "tests/e2e/test_browser_stale_prices.py": CLASS_SELECTORS,
        "tests/e2e/test_browser_time_field.py": CLASS_SELECTORS,
    },
}


def selects_a_class(selector: str) -> bool:
    if selector.startswith(("text=", "xpath=", "//", "internal:")):
        return False
    return bool(CLASS.search(NOT_A_CLASS.sub("", selector)))


def literal_text(node: ast.expr) -> str | None:
    """The text of a string literal; an f-string's placeholders read as ``x``."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        return "".join(
            str(part.value) if isinstance(part, ast.Constant) else "x"
            for part in node.values
        )
    return None


def is_private(name: str) -> bool:
    return name.startswith("_") and not name.startswith("__")


def is_private_target(call: ast.Call) -> bool:
    texts = [literal_text(arg) for arg in call.args[:2]]
    if texts and texts[0] is not None and "." in texts[0]:  # ("pkg.mod.name")
        return any(map(is_private, texts[0].split(".")))
    if len(texts) == 2 and texts[1] is not None:  # (module, "name")
        return is_private(texts[1])
    return False


def is_mock_patch(node: ast.expr) -> bool:
    """``patch`` or ``mock.patch``."""
    if isinstance(node, ast.Name):
        return node.id == "patch"
    return (
        isinstance(node, ast.Attribute)
        and node.attr == "patch"
        and isinstance(node.value, ast.Name)
        and node.value.id == "mock"
    )


def is_patch(func: ast.expr) -> bool:
    """``patch(...)``, ``mock.patch(...)`` or ``patch.object(...)``."""
    if is_mock_patch(func):
        return True
    return (
        isinstance(func, ast.Attribute)
        and func.attr == "object"
        and is_mock_patch(func.value)
    )


def rule_breaks(tree: ast.AST, *, e2e: bool) -> Counter[str]:
    found: Counter[str] = Counter()
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.ImportFrom)
            and node.module == "time"
            and any(alias.name == "sleep" for alias in node.names)
        ):
            found["fixed wait"] += 1
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        name = func.attr if isinstance(func, ast.Attribute) else None
        callee = func.id if isinstance(func, ast.Name) else name
        if name == "wait_for_timeout" or (
            name == "sleep"
            and isinstance(func, ast.Attribute)
            and isinstance(func.value, ast.Name)
            and func.value.id == "time"
        ):
            found["fixed wait"] += 1
        if (callee in {"setattr", "delattr"} or is_patch(func)) and is_private_target(
            node
        ):
            found["private patch"] += 1
        if e2e and name in SELECTOR_METHODS and node.args:
            selector = literal_text(node.args[0])
            if selector is not None and selects_a_class(selector):
                found["class locator"] += 1
    return found


def scan(root: Path) -> dict[str, dict[str, int]]:
    """Rule -> test file -> number of places that break it."""
    breaks: dict[str, dict[str, int]] = {rule: {} for rule in PENDING}
    for path in sorted((root / "tests").rglob("*.py")):
        name = path.relative_to(root).as_posix()
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=name)
        for rule, count in rule_breaks(tree, e2e=name.startswith("tests/e2e/")).items():
            breaks[rule][name] = count
    return breaks


def problems(
    breaks: dict[str, dict[str, int]], pending: dict[str, dict[str, str]]
) -> list[str]:
    found = []
    for rule, files in breaks.items():
        listed = pending.get(rule, {})
        found += [
            f"{rule}: {name} ({count} places)"
            for name, count in sorted(files.items())
            if name not in listed
        ]
        found += [
            f"{rule}: {name} is listed in PENDING but clean; remove it"
            for name in sorted(listed.keys() - files.keys())
        ]
    return found


def test_tests_keep_the_test_rules():
    found = problems(scan(ROOT), PENDING)
    assert not found, (
        "Test code breaks a rule of tests/test_test_rules.py (module docstring):\n"
        + "\n".join(found)
        + "\nWait for a condition (expect, wait_for_function, an Event), patch "
        "a public name, and find elements by role, label, text or test id."
    )


@pytest.mark.parametrize(
    ("name", "code", "rule"),
    [
        ("tests/test_a.py", "import time\ntime.sleep(1)\n", "fixed wait"),
        ("tests/test_a.py", "from time import sleep\n", "fixed wait"),
        ("tests/e2e/test_a.py", "page.wait_for_timeout(50)\n", "fixed wait"),
        (
            "tests/test_a.py",
            'monkeypatch.setattr(cli, "_build_parser", fake)\n',
            "private patch",
        ),
        (
            "tests/test_a.py",
            'monkeypatch.setattr("flight_search.cli._run", fake)\n',
            "private patch",
        ),
        ("tests/test_a.py", 'setattr(cli, "_run", fake)\n', "private patch"),
        ("tests/test_a.py", 'patch("flight_search.cli._run")\n', "private patch"),
        ("tests/test_a.py", 'mock.patch.object(cli, "_run", fake)\n', "private patch"),
        (
            "tests/e2e/test_a.py",
            'page.locator(".price-matrix button")\n',
            "class locator",
        ),
        (
            "tests/e2e/test_a.py",
            'card.locator(f"{panel} section.returns-col")\n',
            "class locator",
        ),
        ("tests/e2e/test_a.py", 'page.locator("li:has(.price)")\n', "class locator"),
        (
            "tests/e2e/test_a.py",
            'page.click(".price-matrix button")\n',
            "class locator",
        ),
    ],
)
def test_the_scan_finds_a_constructed_break(tmp_path, name, code, rule):
    (tmp_path / name).parent.mkdir(parents=True)
    (tmp_path / name).write_text(code)
    assert problems(scan(tmp_path), {}) == [f"{rule}: {name} (1 places)"]
    assert problems(scan(tmp_path), {rule: {name: "pending"}}) == []


@pytest.mark.parametrize(
    "code",
    [
        'page.locator("#results summary")\n',
        'page.locator("input[name=a.b]")\n',
        'page.get_by_role("button", name="Search")\n',
        'page.locator(":has-text(\\"1.5 h\\")")\n',
        'monkeypatch.setattr(cli, "load", fake)\n',
        'monkeypatch.setattr(cli, "__doc__", "x")\n',
        'setattr(cli, "load", fake)\n',
        'patch.object(cli, "load", fake)\n',
        'page.fill("#origin", "e.g. Berlin")\n',
        'row.get_attribute("aria-selected")\n',
        'page.wait_for_function("() => true")\n',
    ],
)
def test_the_scan_leaves_allowed_forms(tmp_path, code):
    (tmp_path / "tests" / "e2e").mkdir(parents=True)
    (tmp_path / "tests" / "e2e" / "test_a.py").write_text(code)
    assert problems(scan(tmp_path), {}) == []


def test_a_listed_clean_file_must_leave_the_list(tmp_path):
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_a.py").write_text("x = 1\n")
    pending = {"fixed wait": {"tests/test_a.py": "pending"}}
    assert problems(scan(tmp_path), pending) == [
        "fixed wait: tests/test_a.py is listed in PENDING but clean; remove it"
    ]
