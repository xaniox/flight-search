"""Links and named test files exist, and no private track identifier is checked in.

AGENTS.md asks for one place per fact and links between the documents; a
renamed file must not leave a dead link. Track notes stay outside the
repository, so their identifiers must not appear in it.
"""

import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

LINK = re.compile(r"\[[^\]]*\]\(\s*<?([^)\s>]+)>?(?:\s+\"[^\"]*\")?\s*\)")
TEST_FILE = re.compile(r"\btests/[\w/.-]+\.(?:py|js)\b")
FORBIDDEN = re.compile(
    r"LOG-DECISION-|LOG-REQUIREMENT-|LOG-QUESTION-|design note|\.qaware-harness",
    re.IGNORECASE,
)
SCANNED_ROOTS = ("src/", "tests/", "docs/", ".github/")
SCANNED_FILES = {"AGENTS.md", "README.md", "CLAUDE.md"}
EXCLUDED = ("src/flight_search/web_assets/vendor/", "tests/project/test_docs.py")


def tracked_files(root: Path) -> list[str]:
    out = subprocess.run(
        ["git", "ls-files", "-z"], cwd=root, capture_output=True, check=True
    ).stdout.decode()
    return [name for name in out.split("\0") if name]


def is_doc(name: str) -> bool:
    if not name.endswith(".md"):
        return False
    return "/" not in name or name.startswith(("docs/", ".github/"))


def dead_links(root: Path, names: list[str]) -> list[str]:
    dead = []
    for name in filter(is_doc, names):
        text = (root / name).read_text(encoding="utf-8")
        for target in LINK.findall(text):
            if re.match(r"[a-z][a-z0-9+.-]*:", target, re.IGNORECASE):
                continue  # http(s), mailto and other absolute URLs
            path = target.split("#", 1)[0]
            if path and not ((root / name).parent / path).exists():
                dead.append(f"{name}: {target}")
        dead += [
            f"{name}: {path}"
            for path in TEST_FILE.findall(text)
            if not (root / path).exists()
        ]
    return dead


def track_identifiers(root: Path, names: list[str]) -> list[str]:
    hits = []
    for name in names:
        if name.startswith(EXCLUDED):
            continue
        if not (name.startswith(SCANNED_ROOTS) or name in SCANNED_FILES):
            continue
        try:
            text = (root / name).read_text(encoding="utf-8")
        except (UnicodeDecodeError, FileNotFoundError):
            continue  # binary assets and files deleted in the work tree
        for number, line in enumerate(text.splitlines(), 1):
            if FORBIDDEN.search(line):
                hits.append(f"{name}:{number}: {line.strip()}")
    return hits


def test_links_and_named_test_files_exist():
    assert dead_links(ROOT, tracked_files(ROOT)) == []


def test_no_private_track_identifiers():
    assert track_identifiers(ROOT, tracked_files(ROOT)) == []


@pytest.mark.parametrize(
    ("name", "text", "expected_dead", "expected_hits"),
    [
        ("AGENTS.md", "See [ADR](docs/adr/0099-gone.md#why).", 1, 0),
        ("docs/a.md", "See [here](b.md#x) and [web](https://x.org/y).", 0, 0),
        ("docs/a.md", "Enforced by `tests/unit/test_gone.py`.", 1, 0),
        ("src/x.py", "# see LOG-DECISION-7 and the Design Note", 0, 1),
        ("README.md", "Notes in .qaware-harness/tracks.", 0, 1),
    ],
)
def test_checks_detect_broken_examples(
    tmp_path, name, text, expected_dead, expected_hits
):
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "b.md").write_text("b")
    (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / name).write_text(text)
    names = [name, "docs/b.md"]
    assert len(dead_links(tmp_path, names)) == expected_dead
    assert len(track_identifiers(tmp_path, names)) == expected_hits


ADR_HEADING = re.compile(r"# ADR (\d{4}) · (.+)")
INDEX_ROW = re.compile(r"\| \[ADR (\d{4}) · ([^\]]+)\]\(([^)]+)\)")


def index_mismatches(adr_dir: Path) -> list[str]:
    """ADR files without an INDEX.md row, or whose row title differs."""
    rows = {
        link: (number, title)
        for number, title, link in INDEX_ROW.findall(
            (adr_dir / "INDEX.md").read_text(encoding="utf-8")
        )
    }
    problems = []
    for path in sorted(adr_dir.glob("[0-9][0-9][0-9][0-9]-*.md")):
        first = path.read_text(encoding="utf-8").splitlines()[0]
        heading = ADR_HEADING.fullmatch(first)
        if heading is None:
            problems.append(f"{path.name}: heading {first!r}")
        elif rows.get(path.name) != heading.groups():
            problems.append(f"{path.name}: index row {rows.get(path.name)}")
    return problems


def test_every_adr_has_its_title_in_the_index():
    assert index_mismatches(ROOT / "docs" / "adr") == []


@pytest.mark.parametrize(
    ("index", "expected"),
    [
        ("| [ADR 0001 · Same title](0001-a.md) | Proposed |", 0),
        ("| [ADR 0001 · Other title](0001-a.md) | Proposed |", 1),
        ("| Decision | Status |", 1),
    ],
)
def test_index_check_detects_broken_examples(tmp_path, index, expected):
    (tmp_path / "INDEX.md").write_text(index)
    (tmp_path / "0001-a.md").write_text("# ADR 0001 · Same title\n")
    assert len(index_mismatches(tmp_path)) == expected


ADR_FILE = re.compile(r"(\d{4})-.*\.md")
ADR_STATUS = re.compile(
    r"\*\*Status:\*\* (Proposed|Accepted|Superseded)\s*$", re.MULTILINE
)
ADR_SUPERSEDES = re.compile(r"\*\*Supersedes:\*\* \[?ADR (\d{4})")
ADR_SUPERSEDED_BY = re.compile(r"\*\*Superseded by:\*\* \[?ADR (\d{4})")
ADR_CITE = re.compile(r"\bADR\s+(\d{4})\b")
ADR_SECTIONS = ("## Context", "## Decision", "## Considered options", "## Consequences")
# docs/adr/TEMPLATE.md: "about 60 lines at most". A superseded ADR is history
# and stays as it was, so the limit holds for the others.
ADR_MAX_LINES = 60


def adr_form_problems(root: Path, names: list[str]) -> list[str]:
    """Status, sections, length and supersede links of docs/adr/INDEX.md."""
    adrs = {}
    for name in names:
        if name.startswith("docs/adr/") and (m := ADR_FILE.fullmatch(name[9:])):
            adrs[m.group(1)] = (name, (root / name).read_text(encoding="utf-8"))
    problems = []
    supersedes, superseded_by = {}, {}
    for number, (name, text) in adrs.items():
        lines = text.splitlines()
        status = ADR_STATUS.search(text)
        if status is None:
            problems.append(f"{name}: no Status line")
        if [line for line in lines if line in ADR_SECTIONS] != list(ADR_SECTIONS):
            problems.append(f"{name}: sections not {ADR_SECTIONS}")
        superseded = status is not None and status.group(1) == "Superseded"
        if not superseded and len(lines) > ADR_MAX_LINES:
            problems.append(f"{name}: {len(lines)} lines > {ADR_MAX_LINES}")
        if m := ADR_SUPERSEDES.search(text):
            supersedes[number] = m.group(1)
        if m := ADR_SUPERSEDED_BY.search(text):
            superseded_by[number] = m.group(1)
        if (status is not None and status.group(1) == "Superseded") != (
            number in superseded_by
        ):
            problems.append(f"{name}: status Superseded without Superseded by")
    for new, old in supersedes.items():
        if superseded_by.get(old) != new:
            problems.append(f"ADR {new} supersedes ADR {old}, not linked back")
    for old, new in superseded_by.items():
        if supersedes.get(new) != old:
            problems.append(f"ADR {old} superseded by ADR {new}, not linked back")
    # A superseded ADR is cited only by itself, INDEX.md and its successor.
    for name in names:
        if name in ("docs/adr/INDEX.md", "tests/project/test_docs.py"):
            continue
        try:
            text = (root / name).read_text(encoding="utf-8")
        except (UnicodeDecodeError, FileNotFoundError):
            continue
        for old in set(ADR_CITE.findall(text)) & superseded_by.keys():
            if name not in (adrs[old][0], adrs.get(superseded_by[old], ("",))[0]):
                problems.append(f"{name}: cites superseded ADR {old}")
    return problems


def test_adrs_keep_the_template_form():
    assert adr_form_problems(ROOT, tracked_files(ROOT)) == []


GOOD_ADR = (
    "# ADR {n} · T\n\n**Status:** {status}\n\n{links}\n\n"
    "## Context\n\n## Decision\n\n## Considered options\n\n## Consequences\n"
)


@pytest.mark.parametrize(
    ("old", "new", "other", "expected"),
    [
        (
            GOOD_ADR.format(
                n="0001", status="Superseded", links="**Superseded by:** ADR 0002"
            ),
            GOOD_ADR.format(
                n="0002", status="Accepted", links="**Supersedes:** ADR 0001"
            ),
            "See ADR 0002.",
            0,
        ),
        (
            GOOD_ADR.format(n="0001", status="Accepted", links=""),
            GOOD_ADR.format(
                n="0002", status="Accepted", links="**Supersedes:** ADR 0001"
            ),
            "",
            1,
        ),
        (
            GOOD_ADR.format(n="0001", status="Superseded", links=""),
            GOOD_ADR.format(n="0002", status="Done", links=""),
            "",
            2,
        ),
        (
            GOOD_ADR.format(
                n="0001", status="Superseded", links="**Superseded by:** ADR 0002"
            ),
            GOOD_ADR.format(
                n="0002", status="Accepted", links="**Supersedes:** ADR 0001"
            ),
            "See ADR 0001.",
            1,
        ),
        (
            GOOD_ADR.format(
                n="0001", status="Superseded", links="**Superseded by:** ADR 0002"
            ),
            GOOD_ADR.format(
                n="0002", status="Accepted", links="**Supersedes:** ADR 0001"
            ),
            "See ADR\n0001.",
            1,
        ),
        (
            GOOD_ADR.format(n="0001", status="Accepted", links="").replace(
                "## Decision\n\n## Considered options",
                "## Considered options\n\n## Decision",
            ),
            GOOD_ADR.format(n="0002", status="Accepted", links="") + "x\n" * 60,
            "",
            2,
        ),
    ],
)
def test_adr_form_check_detects_broken_examples(tmp_path, old, new, other, expected):
    (tmp_path / "docs" / "adr").mkdir(parents=True)
    (tmp_path / "docs" / "adr" / "0001-a.md").write_text(old)
    (tmp_path / "docs" / "adr" / "0002-b.md").write_text(new)
    (tmp_path / "README.md").write_text(other)
    names = ["docs/adr/0001-a.md", "docs/adr/0002-b.md", "README.md"]
    assert len(adr_form_problems(tmp_path, names)) == expected
