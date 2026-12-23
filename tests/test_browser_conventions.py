"""Browser conventions that a scan can decide.

No build step (ADR 0011), so no single-file components. Every component
template is a string marked ``/* HTML */``, because Prettier formats only
marked templates.
"""

import re
from pathlib import Path

WEB_ASSETS = Path(__file__).resolve().parent.parent / "src/flight_search/web_assets"

TEMPLATE = re.compile(r"\btemplate:\s*")
MARKED = re.compile(r"\btemplate:\s*/\* HTML \*/\s*`")
MARKER = "/* HTML */"


def sources() -> dict[str, str]:
    return {
        str(path.relative_to(WEB_ASSETS)): path.read_text(encoding="utf-8")
        for path in sorted(WEB_ASSETS.rglob("*.js"))
        if "vendor" not in path.relative_to(WEB_ASSETS).parts
    }


def test_no_single_file_components() -> None:
    assert sorted(WEB_ASSETS.rglob("*.vue")) == [], (
        "The browser code has no build step (ADR 0011): write a component as a "
        "module with its template as a string marked /* HTML */."
    )


def test_every_template_and_only_templates_carry_the_html_marker() -> None:
    wrong = []
    for name, text in sources().items():
        templates = len(TEMPLATE.findall(text))
        marked = len(MARKED.findall(text))
        markers = text.count(MARKER)
        if not templates == marked == markers:
            wrong.append(
                f"{name}: {templates} template, {marked} marked, {markers} /* HTML */"
            )
    assert wrong == [], "Write each template as template: /* HTML */ `...`."
