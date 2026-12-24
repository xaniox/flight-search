"""The search core knows neither the command line nor the browser server.

ADR 0006, decision 1: only the adapters parse arguments, print or serve, so
both share one core. Ruff cannot check it: its import ban has one code, and
the adapters would lose the ban of ``fli`` with it.
"""

import ast
from pathlib import Path

import flight_search

PACKAGE = Path(flight_search.__file__).parent
ADAPTERS = {"cli.py", "render.py", "settings_file.py", "web.py"}
ADAPTER_PACKAGES = {"argparse", "rich", "flask"}


def imported_packages(source: str) -> set[str]:
    """The top-level packages a module imports, also inside its functions."""
    packages = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            packages |= {alias.name.split(".")[0] for alias in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            packages.add(node.module.split(".")[0])
    return packages


def test_only_the_adapters_import_argparse_rich_or_flask():
    found = {
        path.name: used
        for path in PACKAGE.glob("*.py")
        if (
            used := imported_packages(path.read_text(encoding="utf-8"))
            & ADAPTER_PACKAGES
        )
    }

    assert found.keys() <= ADAPTERS, found
    # The scan sees the imports it forbids elsewhere.
    assert found["cli.py"] >= {"argparse", "rich"}
    assert "flask" in found["web.py"]
