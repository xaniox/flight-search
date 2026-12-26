"""Tests wait for conditions, use public names, share helpers through modules
and find elements by role.

AGENTS.md wants a rule a tool can check reliably to be checked by a tool. Ruff
checks private attribute access in tests (SLF001); it has no rule for the forms
below, so this file scans the test code with ``ast``:

- fixed wait, in ``tests/``: ``time.sleep``, ``from time import sleep`` and
  any ``.wait_for_timeout(...)`` call.
- private patch, in ``tests/``: ``setattr``/``delattr`` (builtin and
  ``monkeypatch``), ``patch``, ``mock.patch`` and ``patch.object`` on a private
  name given as a string, ``(module, "_name")`` or ``("package._module.name")``;
  the string form Ruff's SLF001 does not see.
- private import, in ``tests/``: a private name or module imported from
  ``flight_search``.
- import from a test file, in ``tests/``: shared fakes and helpers live in
  modules of their own, so a test file can be rebuilt without breaking others.
- class locator, in ``tests/e2e/``: a Playwright selector that selects by a
  CSS class (``.price-matrix``, ``section.returns-col``), passed as a literal
  or f-string to ``locator``, ``query_selector(_all)``, ``wait_for_selector``,
  ``eval_on_selector(_all)``, ``frame_locator`` or a Page or Frame shortcut
  that takes a selector first (``click``, ``is_visible`` ...). Element names
  (``summary``), ids (``#results``), attributes (``[name=x]``) and the
  ``get_by_*`` locators do not count; neither does a selector the call gets
  through a variable.

It also limits the length of a test file: one that keeps growing holds several
topics or repeats a requirement.
"""

from __future__ import annotations

import ast
import re
from collections import Counter
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
MAX_LINES = 1000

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


def imported_names(node: ast.AST) -> list[str]:
    """The dotted names an import statement brings in, module first."""
    if isinstance(node, ast.Import):
        return [alias.name for alias in node.names]
    if isinstance(node, ast.ImportFrom):
        return [f"{node.module or ''}.{alias.name}" for alias in node.names]
    return []


def rule_breaks(tree: ast.AST, *, e2e: bool) -> Counter[str]:
    found: Counter[str] = Counter()
    for node in ast.walk(tree):
        for name in imported_names(node):
            parts = name.split(".")
            if parts[0] == "flight_search" and any(map(is_private, parts)):
                found["private import"] += 1
            if any(part.startswith("test_") for part in parts[:-1]) or (
                isinstance(node, ast.Import) and parts[-1].startswith("test_")
            ):
                found["import from a test file"] += 1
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


def problems(root: Path) -> list[str]:
    """One line per rule and test file that breaks it."""
    found = []
    for path in sorted((root / "tests").rglob("*.py")):
        name = path.relative_to(root).as_posix()
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=name)
        breaks = rule_breaks(tree, e2e=name.startswith("tests/e2e/"))
        found += [f"{rule}: {name} ({n} places)" for rule, n in breaks.items()]
    return found


def test_tests_keep_the_test_rules():
    found = problems(ROOT)
    assert not found, (
        "Test code breaks a rule of tests/project/test_test_rules.py (module docstring):\n"
        + "\n".join(found)
        + "\nWait for a condition (expect, wait_for_function, an Event), patch "
        "a public name, and find elements by role, label, text or test id."
    )


def too_long(root: Path) -> list[str]:
    """One line per test file with more than ``MAX_LINES`` lines."""
    found = []
    for path in sorted((root / "tests").rglob("*")):
        if path.suffix in {".py", ".js"}:
            lines = len(path.read_text(encoding="utf-8").splitlines())
            if lines > MAX_LINES:
                name = path.relative_to(root).as_posix()
                found.append(f"{name}: {lines} lines > {MAX_LINES}")
    return found


def test_no_test_file_outgrows_its_topic():
    found = too_long(ROOT)
    assert not found, (
        "Split the file by topic or merge tests of one requirement:\n"
        + "\n".join(found)
    )


@pytest.mark.parametrize("name", ["tests/unit/test_a.py", "tests/js/a.test.js"])
def test_the_limit_finds_a_file_one_line_too_long(tmp_path, name):
    path = tmp_path / name
    path.parent.mkdir(parents=True)
    path.write_text("\n" * MAX_LINES)
    assert too_long(tmp_path) == []
    path.write_text("\n" * (MAX_LINES + 1))
    assert too_long(tmp_path) == [f"{name}: {MAX_LINES + 1} lines > {MAX_LINES}"]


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
        (
            "tests/test_a.py",
            "from flight_search.cli import _build_parser\n",
            "private import",
        ),
        ("tests/test_a.py", "from flight_search import _data\n", "private import"),
        ("tests/test_a.py", "import flight_search._data\n", "private import"),
        ("tests/test_a.py", "from test_b import run\n", "import from a test file"),
        (
            "tests/e2e/test_a.py",
            "def f():\n    from tests.test_b import run\n",
            "import from a test file",
        ),
        ("tests/helper.py", "import test_b\n", "import from a test file"),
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
    assert problems(tmp_path) == [f"{rule}: {name} (1 places)"]


@pytest.mark.parametrize(
    "code",
    [
        'page.locator("#results summary")\n',
        'page.locator("input[name=a.b]")\n',
        'page.get_by_role("button", name="Search")\n',
        'page.locator(":has-text(\\"1.5 h\\")")\n',
        'monkeypatch.setattr(cli, "load", fake)\n',
        "from flight_search import __version__, cli\n",
        "from fake_flights import test_flight\n",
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
    assert problems(tmp_path) == []
