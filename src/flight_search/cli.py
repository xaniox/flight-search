"""Command-line interface."""

from __future__ import annotations

import argparse
import logging
import sys
from collections.abc import Generator, Sequence
from contextlib import contextmanager
from copy import copy
from dataclasses import dataclass, replace
from datetime import date, timedelta
from functools import partial
from pathlib import Path
from time import monotonic
from typing import ClassVar

from rich.console import Console
from rich.markup import escape
from rich.progress import (
    BarColumn,
    Progress,
    SpinnerColumn,
    TextColumn,
    TimeElapsedColumn,
)
from rich.table import Table
from rich.text import Text

from flight_search.airports import (
    AirportDataError,
    AirportInfo,
    build_city_groups,
    display_city,
    distance_km,
    load_airports,
)
from flight_search.config import (
    DEFAULT_COUNTRY,
    DEFAULT_CURRENCY,
    DEFAULT_HOME_AIRPORTS,
    DEFAULT_LANGUAGE,
    DEFAULT_MAX_DISTANCE_KM,
    KARLSRUHE,
    SearchSettings,
)
from flight_search.destinations import (
    BrowserDestinationChoice,
    DestinationChoice,
    select_destinations,
)
from flight_search.detail import add_roundtrip_comparison
from flight_search.discover import DiscoveryAborted, plan_batches
from flight_search.fli_api import BudgetExceeded, ProviderError
from flight_search.links import attach_links
from flight_search.oneway import (
    OnewayAborted,
    OnewayError,
    OnewayPlan,
    OnewayQuery,
    prepare_oneway,
    run_oneway,
)
from flight_search.oneway import uncached_requests as oneway_uncached_requests
from flight_search.refresh import refresh_airports
from flight_search.render import (
    dump_json,
    format_window_line,
    oneway_payload,
    render_best_per_city,
    render_oneway,
    render_results,
    results_payload,
)
from flight_search.roundtrip import (
    RoundtripQuery,
    prepare_roundtrip,
    resolve_roundtrip_destinations,
    uncached_requests,
)
from flight_search.search import run_search
from flight_search.search_setup import (
    AirlineError,
    SearchInputError,
    create_search_resources,
)
from flight_search.settings_file import (
    BUILT_IN_REGIONS,
    ConfigError,
    Settings,
    apply_defaults,
    load,
)

logger = logging.getLogger(__name__)


class _ConsoleLogHandler(logging.Handler):
    """Print through the console shared with Rich progress."""

    _labels: ClassVar[dict[str, str]] = {
        "flight_search.cli": "Search",
        "flight_search.search": "Search",
        "flight_search.web": "Search",
        "flight_search.discover": "Discovery",
        "flight_search.detail": "Confirmation",
        "flight_search.detail.roundtrip": "Round-trip",
        "flight_search.cache": "Cache",
        "fli.search._tfs": "Transport",
    }

    def __init__(self, console: Console) -> None:
        super().__init__()
        self.console = console

    def emit(self, record: logging.LogRecord) -> None:
        try:
            record = copy(record)
            record.name = self._labels.get(record.name, record.name)
            if record.threadName and record.threadName.startswith("discovery_"):
                record.name += f" [{record.threadName.removeprefix('discovery_')}]"
            self.console.print(Text(self.format(record)), soft_wrap=True)
        except Exception:  # noqa: BLE001 - report handler failures via logging
            self.handleError(record)


@contextmanager
def _debug_logging(enabled: bool) -> Generator[Console | None, None, None]:
    if not enabled:
        yield None
        return

    console = Console(stderr=True)
    handler = _ConsoleLogHandler(console)
    handler.setFormatter(
        logging.Formatter(
            "%(asctime)s.%(msecs)03d %(levelname)-7s %(name)-13s | %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )
    )
    loggers = (
        logging.getLogger("flight_search"),
        logging.getLogger("fli.search._tfs"),
    )
    states = [(target, target.level, target.propagate) for target in loggers]
    for target in loggers:
        target.addHandler(handler)
        target.setLevel(logging.DEBUG)
        target.propagate = False
    try:
        yield console
    finally:
        for target, level, propagate in states:
            target.removeHandler(handler)
            target.setLevel(level)
            target.propagate = propagate


def _csv(value: str) -> tuple[str, ...]:
    """The non-empty parts of a comma-separated value, stripped."""
    return tuple(part.strip() for part in value.split(",") if part.strip())


def _csv_tuple(value: str) -> tuple[str, ...]:
    return tuple(part.upper() for part in _csv(value))


def _airline_line(airlines: frozenset[str], allow_codeshare: bool) -> str:
    rule = (
        "selling airline of every leg, codeshares allowed"
        if allow_codeshare
        else "selling and operating airline of every leg"
    )
    return f"airlines {', '.join(sorted(airlines))} ({rule})"


def _weekday_label(days: frozenset[int]) -> str:
    names = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
    return ", ".join(names[day] for day in sorted(days))


def _date_label(value: date) -> str:
    return value.strftime("%a %d %b %Y")


@dataclass(slots=True)
class Reporter:
    console: Console
    quiet: bool
    progress: Progress | None = None

    def start(self, description: str, total: int):
        if self.quiet:
            return lambda done: None
        if self.console.is_terminal:
            progress = Progress(
                SpinnerColumn(),
                TextColumn("{task.description}"),
                BarColumn(),
                TextColumn("{task.completed}/{task.total}"),
                TimeElapsedColumn(),
                console=self.console,
                transient=True,
            )
            task = progress.add_task(description, total=total)
            progress.start()
            self.progress = progress
            return lambda done: progress.update(task, completed=done)

        state = {"last": 0}

        def update(done: int) -> None:
            if done == total or done - state["last"] >= 50:
                state["last"] = done
                self.console.print(f"{description}: {done}/{total}", highlight=False)

        return update

    def stop(self) -> None:
        if self.progress is not None:
            self.progress.stop()
            self.progress = None

    def discovered(self, failures: Sequence[str]) -> None:
        if failures:
            self.console.print(
                f"[yellow]warning:[/yellow] {len(failures)} discovery requests failed; "
                f"first: {failures[0]}"
            )


REGION_HELP = (
    "europe = Europe including Cyprus, the Greek islands and the Canaries, plus "
    "North Africa, Turkey and the Caucasus; weekend = the same within --max-distance-km."
)
EXCLUDE_COUNTRIES_HELP = (
    "Leave out whole countries by ISO code (comma-separated), e.g. RU,BY; "
    "airports named by code are kept."
)
INCLUDE_SMALL_HELP = (
    "Include small scheduled airports (more requests); airports named by "
    "{named} are always used, even when small."
)
AIRLINES_HELP = (
    "Keep only itineraries where the selling and the operating airline of every "
    "leg are in this list of IATA codes (comma-separated), e.g. A3,OA; "
    "--allow-codeshare checks the selling airline only. A leg without a "
    "reported operator counts as operated by its selling airline. The price "
    "shown is the cheapest matching flight Google returned in a batch, so "
    "cheaper matching flights or whole destinations can be missing."
)
MAX_DISTANCE_HELP = "Radius used by --region weekend (default: %(default)g)."

# The options that choose the destinations; their file values give way to any
# of them on the command line (see _drop_file_selection).
SELECTION_OPTIONS = frozenset({"dest", "countries", "region", "add_dest"})
DEST_CONFLICT = (
    "--dest cannot be combined with --region, --countries or --add-dest; "
    "use --add-dest to add airports to a region or countries."
)


class _DefaultsHelpFormatter(argparse.HelpFormatter):
    """Append the default in effect, also one the config file set, to each help.

    Defaults of ``None`` or an empty string mean "not set" and stay unprinted.
    """

    def _get_help_string(self, action):
        help_text = action.help or ""
        if "%(default)" in help_text or action.default in (
            None,
            "",
            argparse.SUPPRESS,
        ):
            return help_text
        return f"{help_text} (default: %(default)s)".lstrip()


class _StoreGiven(argparse.Action):
    """Store the value and note in ``given`` that the command line set it."""

    def __call__(self, parser, namespace, values, option_string=None):
        setattr(namespace, self.dest, values)
        namespace.given = namespace.given | {self.dest}


def _add_dest_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--dest",
        action=_StoreGiven,
        default=None,
        help=(
            "Only these destination airport codes (comma-separated), each fetched "
            "alone; cannot be combined with --region, --countries or --add-dest."
        ),
    )
    parser.add_argument(
        "--add-dest",
        action=_StoreGiven,
        default=None,
        help=(
            "Add destination airport codes (comma-separated) to the region or the "
            "countries; each is fetched alone."
        ),
    )


def _add_exclude_options(parser: argparse.ArgumentParser, *, named: str) -> None:
    parser.add_argument(
        "--exclude",
        default="",
        help="Additional destination airport codes to exclude (comma-separated).",
    )
    parser.add_argument("--exclude-countries", default="", help=EXCLUDE_COUNTRIES_HELP)
    parser.add_argument(
        "--include-small",
        action=argparse.BooleanOptionalAction,
        default=False,
        help=INCLUDE_SMALL_HELP.format(named=named),
    )


def _add_date_range(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--start", required=True, help="Start of the date range (YYYY-MM-DD)."
    )
    parser.add_argument(
        "--end", required=True, help="End of the date range (YYYY-MM-DD)."
    )


def _add_departure_window(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--depart-after",
        default=None,
        help="Earliest outbound departure, local time (HH or HH:MM).",
    )
    parser.add_argument(
        "--depart-before",
        default=None,
        help="Latest outbound departure, local time (HH or HH:MM).",
    )


def _add_airline_and_market_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--airlines", action=_StoreGiven, default="", help=AIRLINES_HELP
    )
    parser.add_argument(
        "--allow-codeshare",
        action=argparse.BooleanOptionalAction,
        default=False,
        help=(
            "With --airlines, check only the selling airline of every leg; "
            "the operating airline may differ."
        ),
    )
    parser.add_argument(
        "--max-stops",
        default="ANY",
        help="ANY, 0/NON_STOP, 1/ONE_STOP or 2+ (default: %(default)s).",
    )
    parser.add_argument(
        "--cabin",
        default="ECONOMY",
        help="ECONOMY, PREMIUM_ECONOMY, BUSINESS or FIRST.",
    )
    parser.add_argument("--adults", type=int, default=1, help="Number of adults.")
    parser.add_argument(
        "--currency", default=DEFAULT_CURRENCY, help="Currency of the prices."
    )
    parser.add_argument(
        "--country",
        default=DEFAULT_COUNTRY,
        help="Country (market) of the Google Flights request.",
    )
    parser.add_argument(
        "--language",
        default=DEFAULT_LANGUAGE,
        help="Language of the Google Flights request.",
    )


def _add_output_and_cache_options(
    parser: argparse.ArgumentParser, settings: Settings
) -> None:
    parser.add_argument(
        "--format",
        choices=("text", "json"),
        default="text",
        help="Output format (default: %(default)s).",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Also write the JSON payload to this file.",
    )
    parser.add_argument(
        "--cache-dir",
        type=Path,
        default=None,
        help=(
            "Cache directory (default: %(default)s)."
            if "cache_dir" in settings.options
            else "Cache directory (default: ~/.cache/flight-search)."
        ),
    )
    parser.add_argument(
        "--cache-ttl",
        default="12h",
        help="Cache lifetime, e.g. 30m, 12h, 2d or 0 to disable (default: %(default)s).",
    )
    parser.add_argument(
        "--cache",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Use the disk cache; --no-cache neither reads nor writes it.",
    )
    parser.add_argument(
        "--concurrency",
        type=int,
        default=6,
        help="Parallel requests (Google is limited to 10/s globally; default: %(default)s).",
    )
    parser.add_argument(
        "--max-requests",
        type=int,
        default=6000,
        help="Search request budget before transport retries (default: %(default)s).",
    )


def _add_run_options(parser: argparse.ArgumentParser, *, verbose_help: str) -> None:
    parser.add_argument(
        "--batch-size",
        type=int,
        default=None,
        help="Destination airports per discovery batch (max 10, and 14 airports total).",
    )
    parser.add_argument(
        "--dry-run",
        action=argparse.BooleanOptionalAction,
        default=False,
        help="Show the plan and request estimate without searching.",
    )
    parser.add_argument(
        "--verbose",
        action=argparse.BooleanOptionalAction,
        default=False,
        help=verbose_help,
    )
    parser.add_argument(
        "--debug",
        action=argparse.BooleanOptionalAction,
        default=False,
        help="Log all search phases, cache activity and transport diagnostics to stderr.",
    )
    parser.add_argument(
        "--quiet",
        action=argparse.BooleanOptionalAction,
        default=False,
        help="Disable progress output.",
    )


# oneway takes only these keys of config.toml as defaults (ADR 0007), named
# regions only through --region NAME, and the region weekend with the radius
# and home of roundtrip. Origins, destinations and
# every other key stay with roundtrip.
ONEWAY_CONFIG_KEYS = (
    "airlines",
    "exclude_countries",
    "allow_codeshare",
    "max_requests",
    "cache_dir",
    "cache_ttl",
    "cache",
    "currency",
    "country",
    "language",
)
ONEWAY_NO_DESTINATION = (
    "oneway needs a destination: --countries, --region, --add-dest or --dest."
)
ONEWAY_REGION_HELP = (
    "Destination regions (comma-separated), united with --countries and "
    "--add-dest: europe = Europe including Cyprus, the Greek islands and the "
    "Canaries, plus North Africa, Turkey and the Caucasus; weekend = the same "
    "within the radius of roundtrip (max_distance_km and home of the config "
    "file)."
)


def _oneway_settings(settings: Settings) -> Settings:
    """The part of the config file that applies to oneway."""
    return replace(
        settings,
        options={
            key: value
            for key, value in settings.options.items()
            if key in ONEWAY_CONFIG_KEYS
        },
    )


def _add_oneway_parser(subparsers, settings: Settings) -> argparse.ArgumentParser:
    """The ``oneway`` command; ``settings`` are the applicable part of the file."""
    region_help = ONEWAY_REGION_HELP
    if settings.regions:
        region_help += f" From the config file: {', '.join(settings.regions)}."
    oneway = subparsers.add_parser(
        "oneway",
        help="Search one-way flights from any airports across a date range.",
        formatter_class=_DefaultsHelpFormatter,
    )
    oneway.add_argument(
        "--origin",
        dest="origins",
        required=True,
        help="Comma-separated origin airports, at most 13.",
    )
    _add_dest_options(oneway)
    oneway.add_argument("--region", action=_StoreGiven, default=None, help=region_help)
    oneway.add_argument(
        "--countries",
        action=_StoreGiven,
        default="",
        help=(
            "Choose destinations by ISO country code from the worldwide dataset "
            "(comma-separated), e.g. ES,IT,IL."
        ),
    )
    _add_exclude_options(oneway, named="--dest, --add-dest or --origin")
    oneway.add_argument(
        "--depart-days",
        default="",
        help="Weekdays allowed for departure, e.g. fri,sat (default: every day).",
    )
    _add_date_range(oneway)
    _add_departure_window(oneway)
    _add_airline_and_market_options(oneway)
    oneway.add_argument(
        "--top",
        type=int,
        default=20,
        help="Number of cities to display (default: %(default)s).",
    )
    oneway.add_argument(
        "--best-per-city",
        action="store_const",
        const=argparse.SUPPRESS,
        dest=argparse.SUPPRESS,
        help="Show the cheapest flight per city (the default).",
    )
    _add_output_and_cache_options(oneway, settings)
    _add_run_options(
        oneway,
        verbose_help="Also print further flights of each city with full leg details.",
    )
    oneway.set_defaults(
        regions=settings.regions,
        given=frozenset(),
        airlines_config_path=settings.path,
        # A usage error of oneway shows the usage of oneway.
        usage_error=oneway.error,
    )
    apply_defaults(settings, {"oneway": oneway})
    return oneway


def _build_parser(settings: Settings | None = None) -> argparse.ArgumentParser:
    """The parser; ``settings`` from the config file add regions and defaults."""
    settings = settings or Settings()
    region_choices = (*BUILT_IN_REGIONS, *settings.regions)
    region_help = REGION_HELP
    if settings.regions:
        region_help += (
            f" From the config file: {', '.join(settings.regions)}"
            " (their countries, no radius)."
        )
    parser = argparse.ArgumentParser(
        prog="flight-search",
        description=(
            "Find cheap round trips, open-jaw itineraries and one-way "
            "flights via Google Flights."
        ),
    )
    parser.add_argument("--version", action="version", version="flight-search 0.1.0")
    subparsers = parser.add_subparsers(dest="command", required=True)

    roundtrip = subparsers.add_parser(
        "roundtrip",
        aliases=["weekend"],
        help="Search round trips and open jaws across a date range.",
        formatter_class=_DefaultsHelpFormatter,
    )
    roundtrip.add_argument(
        "--origin",
        dest="home_airports",
        metavar="ORIGINS",
        default=",".join(DEFAULT_HOME_AIRPORTS),
        help="Comma-separated origin airports (default: %(default)s).",
    )
    _add_dest_options(roundtrip)
    roundtrip.add_argument(
        "--region",
        action=_StoreGiven,
        choices=region_choices,
        default="europe",
        help=region_help,
    )
    roundtrip.add_argument(
        "--max-distance-km",
        type=float,
        default=DEFAULT_MAX_DISTANCE_KM,
        help=MAX_DISTANCE_HELP,
    )
    roundtrip.add_argument(
        "--countries",
        action=_StoreGiven,
        default="",
        help=(
            "Choose destinations by ISO country code from the worldwide dataset "
            "instead of the default region, e.g. ES,IT,IL; --region weekend keeps its radius."
        ),
    )
    _add_exclude_options(roundtrip, named="--dest, --add-dest or --origin")
    roundtrip.add_argument(
        "--depart-days",
        default="fri",
        help="Weekdays allowed for departure (default: %(default)s).",
    )
    roundtrip.add_argument(
        "--return-days",
        default="sun",
        help="Weekdays allowed for the return (default: %(default)s).",
    )
    _add_date_range(roundtrip)
    roundtrip.add_argument(
        "--min-nights", type=int, default=1, help="Fewest nights at the destination."
    )
    roundtrip.add_argument(
        "--max-nights", type=int, default=4, help="Most nights at the destination."
    )
    _add_departure_window(roundtrip)
    roundtrip.add_argument(
        "--return-depart-after",
        default=None,
        help="Earliest return departure from the destination, local time (HH or HH:MM).",
    )
    roundtrip.add_argument(
        "--return-arrive-before",
        default=None,
        help="Latest return arrival at the origin airport, local time (HH or HH:MM).",
    )
    _add_airline_and_market_options(roundtrip)
    roundtrip.add_argument(
        "--top",
        type=int,
        default=20,
        help="Number of results to display (default: %(default)s).",
    )
    roundtrip.add_argument(
        "--best-per-city",
        action=argparse.BooleanOptionalAction,
        default=False,
        help="Also show the cheapest confirmed itinerary per destination city.",
    )
    roundtrip.add_argument(
        "--compare-roundtrip",
        action=argparse.BooleanOptionalAction,
        default=False,
        help=(
            "Price conventional same-airport round-trips for comparison across "
            "all airlines, even when --airlines filters the itinerary."
        ),
    )
    _add_output_and_cache_options(roundtrip, settings)
    roundtrip.add_argument(
        "--max-candidates",
        type=int,
        default=60,
        help=(
            "City/date-pair candidates confirmed with requests in phase 2 "
            "(default: %(default)s); pairs known without a request, cached or from "
            "airports fetched alone, are confirmed on top."
        ),
    )
    roundtrip.add_argument(
        "--per-city",
        type=int,
        default=3,
        help="Maximum date pairs per city among the confirmed candidates (default: %(default)s).",
    )
    _add_run_options(roundtrip, verbose_help="Print full leg details.")

    oneway = _add_oneway_parser(subparsers, _oneway_settings(settings))

    airports = subparsers.add_parser(
        "airports",
        help="List the airport dataset.",
        formatter_class=_DefaultsHelpFormatter,
    )
    airports.add_argument(
        "--countries",
        action=_StoreGiven,
        default="",
        help=(
            "Show the airports of these ISO country codes (comma-separated) "
            "instead of the default region; --region weekend keeps its radius."
        ),
    )
    airports.add_argument(
        "--exclude-countries", default="", help=EXCLUDE_COUNTRIES_HELP
    )
    airports.add_argument(
        "--include-small",
        action=argparse.BooleanOptionalAction,
        default=False,
        help=INCLUDE_SMALL_HELP.format(named="--dest"),
    )
    airports.add_argument(
        "--region",
        action=_StoreGiven,
        choices=region_choices,
        default="europe",
        help=region_help,
    )
    airports.add_argument(
        "--max-distance-km",
        type=float,
        default=DEFAULT_MAX_DISTANCE_KM,
        help=MAX_DISTANCE_HELP,
    )
    airports.add_argument(
        "--dest",
        action=_StoreGiven,
        default=None,
        help=(
            "Only show these codes (comma-separated); overrides --countries, "
            "the region and the radius of --region weekend."
        ),
    )

    web = subparsers.add_parser(
        "web", help="Serve the round-trip and one-way search in a local browser."
    )
    web.add_argument(
        "--port", type=int, default=8765, help="Local port (default: %(default)s)."
    )
    web.add_argument(
        "--debug",
        action=argparse.BooleanOptionalAction,
        default=settings.options.get("debug", True),
        help="Log search phases and transport diagnostics to stderr (default: %(default)s).",
    )

    refresh = subparsers.add_parser(
        "refresh-airports",
        help="Regenerate the vendored airport dataset from OurAirports.",
    )
    refresh.add_argument("--url", default=None)

    for subparser in (roundtrip, airports):
        subparser.set_defaults(
            center=settings.home or KARLSRUHE,
            regions=settings.regions,
            given=frozenset(),
        )
    roundtrip.set_defaults(airlines_config_path=settings.path)
    apply_defaults(settings, {"roundtrip": roundtrip, "airports": airports})
    # The region weekend of oneway is the radius of roundtrip.
    oneway.set_defaults(
        center=roundtrip.get_default("center"),
        max_distance_km=roundtrip.get_default("max_distance_km"),
    )
    return parser


def _drop_file_selection(args) -> None:
    """Let a destination choice on the command line beat the file's.

    ``countries`` takes precedence over ``region`` whatever their source, and a
    ``dest`` of the file beats the file's region, so a ``countries`` or
    ``dest`` from the config file would beat a ``--region`` on the command
    line. Once the command line names any of the four selection options, the
    file's ``countries``, ``dest`` and ``add_dest`` are dropped.
    """
    if args.given & SELECTION_OPTIONS:
        if "countries" not in args.given:
            args.countries = ""
        if "dest" not in args.given:
            args.dest = None
        if "add_dest" not in args.given and hasattr(args, "add_dest"):
            args.add_dest = None


def _dest_conflict(args) -> bool:
    """``dest`` together with another selection; a conflict exits 2 (ADR 0004).

    On the command line, ``--dest`` conflicts with any other selection option
    given, even an empty one, and an empty ``--dest`` with any of them. A
    ``--dest`` alone beats the file's region; the file's ``countries`` and
    ``add_dest`` were dropped already. A ``dest`` of the file conflicts with
    the file's ``countries``, ``add_dest`` or named region, and beats its
    built-in region. Every command that chooses destinations checks here.
    """
    if "dest" in args.given:
        return bool(args.given & (SELECTION_OPTIONS - {"dest"}))
    return bool(args.dest) and bool(getattr(args, "add_dest", None) or _countries(args))


def _countries(args) -> frozenset[str]:
    """``--countries``, else the countries of a named region from the config file."""
    region = args.regions.get(args.region)
    return frozenset(_csv_tuple(args.countries)) or (
        region.countries if region else frozenset()
    )


def _destination_choice(args, **extra) -> DestinationChoice:
    """The destination options of ``roundtrip`` and ``airports`` as one choice."""
    added = getattr(args, "add_dest", None)
    return DestinationChoice(
        codes=_csv_tuple(args.dest) if args.dest else (),
        added_codes=_csv_tuple(added) if added else (),
        countries=_countries(args),
        region=args.region,
        max_distance_km=args.max_distance_km,
        include_small=args.include_small,
        exclude_countries=frozenset(_csv_tuple(args.exclude_countries)),
        **extra,
    )


def _roundtrip_regions(args) -> list[str] | None:
    """The region a round-trip selection applies, for the JSON ``query``.

    Codes replace the region, and so do countries given directly, except for
    ``weekend``, whose radius still cuts them (``_select_choice``). The
    countries of a config region are that region (``_countries``).
    """
    choice = _destination_choice(args)
    if choice.codes:
        return None
    if _csv_tuple(args.countries) and choice.region != "weekend":
        return None
    return [choice.region]


def _destination_query(args, regions: list[str] | None) -> dict:
    """The destination options in the JSON ``query``, alike in both modes.

    ``regions`` is the mode's list of regions, None when none applies. The
    ``--dest`` codes go under ``dest``, as ``destinations`` names every
    resolved target in the core (ADR 0007).
    """
    return {
        "regions": regions,
        "countries": list(_csv_tuple(args.countries)) if args.countries else None,
        "dest": list(_csv_tuple(args.dest)) if args.dest else None,
        "added_destinations": (
            list(_csv_tuple(args.add_dest)) if args.add_dest else None
        ),
    }


def _select_airports(
    args, origins: tuple[str, ...]
) -> tuple[tuple[AirportInfo, ...], list[str]]:
    return resolve_roundtrip_destinations(
        origins,
        _destination_choice(args, exclude_codes=frozenset(_csv_tuple(args.exclude))),
        center=args.center,
        airport_loader=load_airports,
        warn_unknown_origins=True,
    )


def _build_settings(args) -> SearchSettings:
    return SearchSettings(
        cabin=args.cabin.upper(),
        max_stops=args.max_stops.upper(),
        adults=args.adults,
        currency=args.currency.upper(),
        country=args.country.upper() if args.country else None,
        language=args.language or None,
    )


def _roundtrip_query(args) -> RoundtripQuery:
    return RoundtripQuery(
        start=args.start,
        end=args.end,
        depart_days=(args.depart_days,),
        return_days=(args.return_days,),
        min_nights=args.min_nights,
        max_nights=args.max_nights,
        origins=_csv_tuple(args.home_airports),
        destination=_destination_choice(
            args, exclude_codes=frozenset(_csv_tuple(args.exclude))
        ),
        center=args.center,
        settings=_build_settings(args),
        max_requests=args.max_requests,
        depart_after=args.depart_after,
        depart_before=args.depart_before,
        return_depart_after=args.return_depart_after,
        return_arrive_before=args.return_arrive_before,
        airline_codes=tuple(args.airlines.split(",")),
        allow_codeshare=args.allow_codeshare,
        batch_size=args.batch_size,
        max_candidates=args.max_candidates,
        concurrency=args.concurrency,
        per_city=args.per_city,
    )


def _airline_source(args) -> str:
    """Where ``--airlines`` came from, for the message of an invalid code."""
    if args.airlines_config_path is not None and "airlines" not in args.given:
        return f"{args.airlines_config_path}: 'airlines'"
    return "--airlines"


def _write_output(payload: dict, path: Path, error_console: Console) -> bool:
    """Write the JSON payload to ``--output``; False after reporting a failure."""
    import json

    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8"
        )
    except OSError as exc:
        error_console.print(
            f"[bold red]Error:[/bold red] --output {escape(str(path))}: "
            f"{escape(str(exc))}",
            soft_wrap=True,
        )
        return False
    error_console.print(f"Wrote {escape(str(path))}", soft_wrap=True)
    return True


def _request_limit_exceeded(estimate: int, limit: int, console: Console) -> bool:
    if estimate <= limit:
        return False
    console.print(
        f"[bold red]Error:[/bold red] this run needs ~{estimate} requests, "
        f"above --max-requests {limit}. Narrow the destinations or the dates, "
        "or raise the limit."
    )
    return True


def _run_roundtrip(args, *, error_console: Console | None = None) -> int:
    started = monotonic()
    console = Console()
    error_console = error_console or Console(stderr=True)
    reporter = Reporter(console=error_console, quiet=args.quiet)

    airline_source = _airline_source(args)
    query = _roundtrip_query(args)
    try:
        plan = prepare_roundtrip(
            query,
            today=date.today(),
            destination_resolver=partial(_select_airports, args, query.origins),
            airline_source=airline_source,
        )
    except SearchInputError as exc:
        for warning in exc.warnings:
            error_console.print(f"[yellow]warning:[/yellow] {warning}")
        error_console.print(
            f"[bold red]Error:[/bold red] {escape(str(exc))}",
            soft_wrap=isinstance(exc, AirlineError),
        )
        return 2
    except (AirportDataError, ValueError) as exc:
        error_console.print(f"[bold red]Error:[/bold red] {exc}")
        return 2

    for warning in plan.warnings:
        error_console.print(f"[yellow]warning:[/yellow] {warning}")

    request = plan.request
    origins = request.origins
    destinations = request.destinations
    pairs = request.pairs
    start, end = plan.start, plan.end
    depart_days, return_days = plan.depart_days, plan.return_days
    depart_dates, return_dates = plan.depart_dates, plan.return_dates
    depart_window, return_window = request.depart_window, request.return_window
    settings = request.settings
    airlines = request.airlines
    batch_size = request.batch_size
    try:
        cache, budget = create_search_resources(
            cache_dir=args.cache_dir,
            cache_ttl=args.cache_ttl,
            cache_enabled=args.cache,
            request_limit=args.max_requests,
        )
    except (ValueError, OverflowError) as exc:
        _print_cache_ttl_error(args.cache_ttl, exc, error_console)
        return 2
    # Like the browser: only the requests the cache cannot answer (ADR 0005).
    estimated = uncached_requests(plan, cache)
    batches, single_codes = plan_batches(
        (a.iata for a in destinations), request.explicit, batch_size
    )
    fetch_groups = f"{max(1, len(batches))} batches"
    if single_codes:
        broad_batches = len(batches)
        explicit = len(single_codes)
        singles = f"{explicit} single {'airport' if explicit == 1 else 'airports'}"
        fetch_groups = (
            f"({broad_batches} {'batch' if broad_batches == 1 else 'batches'} + "
            f"{singles})"
            if broad_batches
            else f"({singles})"
        )
    cities = build_city_groups(destinations)
    carrier_label = ", ".join(sorted(airlines)) or "any airline"
    if airlines and args.allow_codeshare:
        carrier_label += " (codeshares allowed)"
    logger.debug(
        "%s: %s · %s to %s · %d date pairs, %d destinations · %d per batch · %s "
        "· estimated requests: %d (budget: %d)",
        "Dry run" if args.dry_run else "Plan",
        ", ".join(origins),
        start,
        end,
        len(pairs),
        len(destinations),
        batch_size,
        carrier_label,
        estimated,
        args.max_requests,
    )

    if args.format == "text":
        console.print()
        console.print(f"[bold]Round trips from {', '.join(origins)}[/bold]")
        console.print(
            f"{_date_label(start)} – {_date_label(end)} · depart {_weekday_label(depart_days)}"
            f" · return {_weekday_label(return_days)} · {args.min_nights}–{args.max_nights} nights"
        )
        console.print(format_window_line(depart_window.label(), return_window.label()))
        if airlines:
            console.print(_airline_line(airlines, args.allow_codeshare))
        console.print(
            f"{len(destinations)} destination airports in {len(cities)} cities · "
            f"{len(pairs)} date pairs · up to "
            f"{_requests_label(estimated, plan.estimated_requests)} "
            f"({len(depart_dates)} depart + {len(return_dates)} return dates × "
            f"{fetch_groups})"
        )
        console.print()

    if args.dry_run:
        error_console.print("[bold]Dry run — no requests made.[/bold]")
        for pair in pairs[:10]:
            error_console.print(f"  {pair.depart} → {pair.ret} ({pair.nights} nights)")
        if len(pairs) > 10:
            error_console.print(f"  … and {len(pairs) - 10} more date pairs")
        return 0

    if _request_limit_exceeded(estimated, args.max_requests, error_console):
        return 2
    logger.debug(
        "Cache: %s", f"enabled (TTL {args.cache_ttl})" if cache.active else "disabled"
    )

    try:
        result = run_search(request, cache=cache, budget=budget, progress=reporter)
    except KeyboardInterrupt:
        # run_discovery cancelled the queued requests; running ones have ended.
        error_console.print("[bold red]Cancelled.[/bold red]")
        return 130
    except DiscoveryAborted as exc:
        error_console.print(f"[bold red]Error:[/bold red] {escape(str(exc))}")
        return 2
    except Exception as exc:
        logger.debug("Search failed", exc_info=True)
        error_console.print(f"[bold red]Error:[/bold red] {type(exc).__name__}: {exc}")
        return 2

    airline_filter = f"--airlines {','.join(sorted(airlines))}" if airlines else ""
    if not result.stats.candidates:
        explanation = (
            f"No priced flights matched the search with {airline_filter}. "
            "Try adjusting the airline filter or widening the date range or region."
            if airlines
            else "Google returned no rows for the selected airports/dates. "
            "Try a wider date range or region."
        )
        error_console.print(f"[bold red]No priced candidates.[/bold red] {explanation}")
        return 1

    pool_size = max(args.top, 100) if args.best_per_city else args.top
    itineraries = result.itineraries()
    pool = itineraries[:pool_size]
    logger.debug(
        "Ranked %d itineraries (kept %d for display)", len(itineraries), len(pool)
    )
    if not pool:
        explanation = (
            f"No detailed results matched the search with {airline_filter}. "
            "Try adjusting the airline filter or choosing another date range."
            if airlines
            else "Calendar prices did not reproduce in detailed searches; try another date range."
        )
        error_console.print(
            f"[bold red]No itineraries confirmed.[/bold red] {explanation}"
        )
        return 1

    attach_links(pool, settings)
    displayed = pool[: args.top]
    if args.compare_roundtrip:
        update = reporter.start("Pricing round-trips", len(displayed))
        try:
            add_roundtrip_comparison(
                displayed,
                origins=origins,
                settings=settings,
                cache=cache,
                budget=budget,
            )
            update(len(displayed))
        except BudgetExceeded:
            # The itineraries priced before the limit keep their comparison.
            error_console.print(
                "[yellow]warning:[/yellow] Request budget reached; "
                "round-trip comparison incomplete."
            )
        except ProviderError as exc:
            # The itineraries priced before the failure keep their comparison.
            error_console.print(
                "[yellow]warning:[/yellow] Round-trip comparison failed: "
                f"{escape(str(exc))}; prices incomplete.",
                soft_wrap=True,
            )
        except KeyboardInterrupt:
            error_console.print("[bold red]Cancelled.[/bold red]")
            return 130
        finally:
            reporter.stop()

    found = result.stats
    failures = list(result.failures)
    stats = {
        "destination_airports": found.destination_airports,
        "cities": found.cities,
        "date_pairs": found.date_pairs,
        "distinct_departure_dates": found.distinct_departure_dates,
        "distinct_return_dates": found.distinct_return_dates,
        "batch_size": found.batch_size,
        "candidates": found.candidates,
        "shortlisted": found.shortlisted,
        "confirmed_pool": len(pool),
        "discovery_requests": found.discovery_requests,
        "requests": budget.used,
        "cache_hits": cache.stats.hits,
        "cache_misses": cache.stats.misses,
        "discovery_failures": len(failures),
    }
    query = {
        "origins": list(origins),
        "depart_days": sorted(depart_days),
        "return_days": sorted(return_days),
        "start": start.isoformat(),
        "end": end.isoformat(),
        "min_nights": args.min_nights,
        "max_nights": args.max_nights,
        **_destination_query(args, _roundtrip_regions(args)),
        "airlines": sorted(airlines),
        "allow_codeshare": bool(airlines) and args.allow_codeshare,
        "settings": settings.cache_key(),
    }
    compare_across_airlines = args.compare_roundtrip and bool(airlines)
    if compare_across_airlines:
        query["roundtrip_airlines"] = []
    windows = {
        "departure": depart_window.label(),
        "return": return_window.label(),
    }
    payload = results_payload(
        displayed,
        query=query,
        stats=stats,
        failed=failures,
        windows=windows,
    )

    if args.output and not _write_output(payload, args.output, error_console):
        return 2

    if args.format == "json":
        dump_json(payload, console)
    else:
        query_lines = [
            (
                f"{len(destinations)} airports · {len(cities)} cities · "
                f"{stats['requests']} requests · cache {stats['cache_hits']} hits"
            ),
        ]
        if compare_across_airlines:
            query_lines.append(
                "vs RT uses a conventional round-trip across all airlines."
            )
        render_results(
            displayed,
            console=console,
            query_lines=query_lines,
            show_roundtrip=args.compare_roundtrip,
            verbose=args.verbose,
        )
        if args.best_per_city:
            render_best_per_city(pool, console=console)

    logger.debug(
        "Finished in %.0f ms · results shown: %d · requests: %d · cache: %d hits, "
        "%d misses, %d writes · discovery failures: %d",
        (monotonic() - started) * 1000,
        len(displayed),
        budget.used,
        cache.stats.hits,
        cache.stats.misses,
        cache.stats.writes,
        len(failures),
    )
    return 0


def _oneway_query(args) -> OnewayQuery:
    """The query of ``oneway``; explicit codes are upper-cased here."""
    return OnewayQuery(
        origins=_csv_tuple(args.origins),
        start=args.start,
        end=args.end,
        depart_days=(args.depart_days,) if args.depart_days else (),
        destination=BrowserDestinationChoice(
            regions=_csv(args.region or ""),
            countries=frozenset(_csv_tuple(args.countries)),
            # --dest is alone (DEST_CONFLICT), so both name the explicit airports.
            codes=_csv_tuple(args.dest or args.add_dest or ""),
            configured_regions=args.regions,
            max_distance_km=args.max_distance_km,
            exclude_codes=frozenset(_csv_tuple(args.exclude)),
            include_small=args.include_small,
            exclude_countries=frozenset(_csv_tuple(args.exclude_countries)),
        ),
        center=args.center,
        depart_after=args.depart_after,
        depart_before=args.depart_before,
        airline_codes=tuple(args.airlines.split(",")),
        allow_codeshare=args.allow_codeshare,
        settings=_build_settings(args),
        batch_size=args.batch_size,
        concurrency=args.concurrency,
    )


def _cities(count: int) -> str:
    return "city" if count == 1 else "cities"


def _oneway_fetch_groups(plan: OnewayPlan) -> str:
    batches, singles = len(plan.batches), len(plan.explicit)
    parts = []
    if batches:
        parts.append(f"{batches} {'batch' if batches == 1 else 'batches'}")
    if singles:
        parts.append(f"{singles} single {'airport' if singles == 1 else 'airports'}")
    return parts[0] if len(parts) == 1 else f"({' + '.join(parts)})"


def _requests_label(uncached: int, planned: int) -> str:
    """The header count: the uncached requests, beside the plan when they differ."""
    if uncached < planned:
        return f"~{uncached} requests, {planned} planned, the rest cached"
    return f"~{uncached} requests"


def _print_oneway_header(plan: OnewayPlan, estimated: int, console: Console) -> None:
    days = len(plan.days)
    cities = build_city_groups(plan.destinations)
    weekdays = plan.depart_days
    depart = "every day" if len(weekdays) == 7 else _weekday_label(weekdays)
    window = plan.window.label()
    console.print()
    console.print(f"[bold]One-way flights from {', '.join(plan.origins)}[/bold]")
    console.print(
        f"{_date_label(plan.start)} – {_date_label(plan.end)} · depart {depart}"
    )
    console.print(
        "Any departure time"
        if window == "any time"
        else format_window_line(window, "any time")
    )
    if plan.airlines:
        console.print(_airline_line(plan.airlines, plan.allow_codeshare))
    console.print(
        f"{len(plan.destinations)} destination airports in {len(cities)} {_cities(len(cities))} · "
        f"{days} departure {'day' if days == 1 else 'days'} · up to "
        f"{_requests_label(estimated, plan.estimated_requests)} "
        f"({days} {'day' if days == 1 else 'days'}"
        f" × {_oneway_fetch_groups(plan)})"
    )
    console.print()


def _print_cache_ttl_error(cache_ttl, exc: Exception, error_console: Console) -> None:
    error_console.print(
        f"[bold red]Error:[/bold red] --cache-ttl {escape(repr(cache_ttl))}: "
        f"{escape(str(exc))}",
        soft_wrap=True,
    )


def _run_oneway(args, *, error_console: Console | None = None) -> int:
    started = monotonic()
    console = Console()
    error_console = error_console or Console(stderr=True)
    reporter = Reporter(console=error_console, quiet=args.quiet)

    try:
        plan = prepare_oneway(
            _oneway_query(args),
            today=date.today(),
            airport_loader=load_airports,
            airline_source=_airline_source(args),
        )
    # Round trip catches SearchInputError, this path only OnewayError: a new
    # one-way input error must derive from OnewayError, or it escapes as a
    # traceback.
    except OnewayError as exc:
        for warning in exc.warnings:
            error_console.print(f"[yellow]warning:[/yellow] {warning}")
        error_console.print(
            f"[bold red]Error:[/bold red] {escape(str(exc))}", soft_wrap=True
        )
        return 2
    except AirportDataError as exc:
        error_console.print(f"[bold red]Error:[/bold red] {exc}")
        return 2

    try:
        cache, budget = create_search_resources(
            cache_dir=args.cache_dir,
            cache_ttl=args.cache_ttl,
            cache_enabled=args.cache,
            request_limit=args.max_requests,
        )
    except (ValueError, OverflowError) as exc:
        _print_cache_ttl_error(args.cache_ttl, exc, error_console)
        return 2
    # Like the browser: only the fetches the cache cannot answer (ADR 0005).
    estimated = oneway_uncached_requests(plan, cache)

    for warning in plan.warnings:
        error_console.print(f"[yellow]warning:[/yellow] {warning}")
    logger.debug(
        "%s: %s · %s to %s · %d departure days, %d destinations · %d batches + %d "
        "single airports · estimated requests: %d (budget: %d)",
        "Dry run" if args.dry_run else "Plan",
        ", ".join(plan.origins),
        plan.start,
        plan.end,
        len(plan.days),
        len(plan.destinations),
        len(plan.batches),
        len(plan.explicit),
        estimated,
        args.max_requests,
    )
    if args.format == "text":
        _print_oneway_header(plan, estimated, console)

    if args.dry_run:
        if args.format == "json":
            dump_json({"estimated_requests": estimated}, console)
        error_console.print("[bold]Dry run — no requests made.[/bold]")
        for day in plan.days[:10]:
            error_console.print(f"  {_date_label(day)}")
        if len(plan.days) > 10:
            error_console.print(f"  … and {len(plan.days) - 10} more departure days")
        return 0

    if _request_limit_exceeded(estimated, args.max_requests, error_console):
        return 2

    try:
        result = run_oneway(plan, cache=cache, budget=budget, progress=reporter)
    except KeyboardInterrupt:
        # run_oneway cancelled the queued fetches; running ones have ended.
        error_console.print("[bold red]Cancelled.[/bold red]")
        return 130
    except OnewayAborted as exc:
        error_console.print(
            f"[bold red]Error:[/bold red] {escape(str(exc))}", soft_wrap=True
        )
        return 2
    except Exception as exc:
        logger.debug("Search failed", exc_info=True)
        error_console.print(f"[bold red]Error:[/bold red] {type(exc).__name__}: {exc}")
        return 2

    failed = [
        f"{failure.day.isoformat()} {','.join(failure.codes)}: {failure.message}"
        for failure in result.failures
    ]
    if failed and len(failed) == len(plan.fetches):
        error_console.print(
            f"[bold red]Error:[/bold red] all {len(failed)} one-way requests "
            f"failed; first: {escape(failed[0])}",
            soft_wrap=True,
        )
        return 2
    if failed:
        error_console.print(
            f"[yellow]warning:[/yellow] {len(failed)} one-way requests failed; "
            f"first: {escape(failed[0])}",
            soft_wrap=True,
        )
    if not result.cities:
        explanation = (
            "No flight matched the search with "
            f"--airlines {','.join(sorted(plan.airlines))}. Try adjusting the "
            "airline filter or widening the dates or destinations."
            if plan.airlines
            else "Google returned no flights for the selected airports and dates. "
            "Try wider dates or destinations."
        )
        error_console.print(
            f"[bold red]No one-way flights found.[/bold red] {explanation}"
        )
        return 1

    shown = list(result.cities[: args.top])
    cities = build_city_groups(plan.destinations)
    stats = {
        "destination_airports": len(plan.destinations),
        "cities": len(cities),
        "departure_days": len(plan.days),
        "batches": len(plan.batches),
        "single_airports": len(plan.explicit),
        "estimated_requests": estimated,
        "cities_found": len(result.cities),
        "requests": result.requests,
        "cache_hits": cache.stats.hits,
        "cache_misses": cache.stats.misses,
        "failures": len(failed),
    }
    query = {
        "origins": list(plan.origins),
        "depart_days": sorted(plan.depart_days),
        "start": plan.start.isoformat(),
        "end": plan.end.isoformat(),
        **_destination_query(args, list(_csv(args.region)) if args.region else None),
        "airlines": sorted(plan.airlines),
        "allow_codeshare": bool(plan.airlines) and plan.allow_codeshare,
        "settings": plan.settings.cache_key(),
    }
    payload = oneway_payload(
        shown,
        settings=plan.settings,
        query=query,
        stats=stats,
        failed=failed,
        windows={"departure": plan.window.label()},
    )

    if args.output and not _write_output(payload, args.output, error_console):
        return 2

    if args.format == "json":
        dump_json(payload, console)
    else:
        render_oneway(
            shown,
            settings=plan.settings,
            console=console,
            query_lines=[
                (
                    f"{len(plan.destinations)} airports · {len(cities)} {_cities(len(cities))} · "
                    f"{stats['requests']} requests · cache {stats['cache_hits']} hits"
                )
            ],
            verbose=args.verbose,
        )

    logger.debug(
        "Finished in %.0f ms · cities shown: %d · requests: %d · cache: %d hits, "
        "%d misses, %d writes · failures: %d",
        (monotonic() - started) * 1000,
        len(shown),
        result.requests,
        cache.stats.hits,
        cache.stats.misses,
        cache.stats.writes,
        len(failed),
    )
    return 0


def _run_airports(args) -> int:
    console = Console()
    try:
        airports = load_airports(include_small=True)
    except AirportDataError as exc:
        console.print(f"[bold red]Error:[/bold red] {exc}")
        return 2
    # The listing leaves unknown codes out without a warning.
    selected, _ = select_destinations(
        _destination_choice(args),
        airports=airports,
        center=args.center,
    )
    table = Table(box=None)
    table.add_column("IATA", style="cyan")
    table.add_column("City")
    table.add_column("Country")
    table.add_column("Airport")
    table.add_column("km", justify="right")
    for airport in selected:
        table.add_row(
            airport.iata,
            display_city(airport),
            airport.country,
            airport.name,
            f"{distance_km(airport, args.center):.0f}",
        )
    console.print(f"{len(selected)} airports")
    console.print(table)
    return 0


def _run_refresh(args) -> int:
    console = Console()
    try:
        stats = refresh_airports(url=args.url) if args.url else refresh_airports()
    except Exception as exc:  # noqa: BLE001
        console.print(f"[bold red]Error:[/bold red] {type(exc).__name__}: {exc}")
        return 2
    console.print(
        f"Wrote {stats['total']} airports "
        f"({stats['medium_large']} medium/large, {stats['small']} small)"
    )
    return 0


ROUNDTRIP_COMMANDS = ("roundtrip", "weekend")
CONFIGURED_COMMANDS = (*ROUNDTRIP_COMMANDS, "oneway", "airports", "web")


def _run_web(parser: argparse.ArgumentParser, port: int) -> int:
    from waitress import serve

    from flight_search.web import create_app

    if not 1 <= port <= 65535:
        parser.error("--port must be between 1 and 65535")

    today = date.today()
    # The form's defaults come from parsing a synthetic roundtrip command, so
    # config.toml and the CLI defaults apply exactly as on the command line
    # (ADR 0007); the dates are today plus two weeks and roll daily.
    defaults = parser.parse_args(
        [
            "roundtrip",
            "--start",
            today.isoformat(),
            "--end",
            (today + timedelta(days=13)).isoformat(),
        ]
    )
    if _dest_conflict(defaults):
        parser.error(DEST_CONFLICT)
    app = create_app(
        _roundtrip_query(defaults),
        configured_regions=defaults.regions,
        cache_dir=defaults.cache_dir,
        cache_ttl=defaults.cache_ttl,
        cache_enabled=defaults.cache,
        rolling_dates=True,
    )
    Console().print(f"Open http://127.0.0.1:{port} in your browser.")
    # Loopback only: a personal tool with the user's config and cache (ADR 0009).
    serve(app, host="127.0.0.1", port=port)
    return 0


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    # The subcommand is the first word that is not an option; the config file
    # is read only for the commands it configures (ADR 0007), so
    # --help, --version and refresh-airports work with a broken file.
    command = next((arg for arg in argv if not arg.startswith("-")), None)
    try:
        settings = load() if command in CONFIGURED_COMMANDS else Settings()
        parser = _build_parser(settings)
    except ConfigError as exc:
        _build_parser().error(str(exc))
    args = parser.parse_args(argv)
    if args.command == "web":
        with _debug_logging(args.debug):
            return _run_web(parser, args.port)
    if args.command in (*ROUNDTRIP_COMMANDS, "airports"):
        _drop_file_selection(args)
    if args.command in ROUNDTRIP_COMMANDS:
        if _dest_conflict(args):
            parser.error(DEST_CONFLICT)
        if not args.debug:
            return _run_roundtrip(args)
        with _debug_logging(args.debug) as error_console:
            return _run_roundtrip(args, error_console=error_console)
    if args.command == "oneway":
        if _dest_conflict(args):
            args.usage_error(DEST_CONFLICT)
        if not (args.dest or args.add_dest or args.region or args.countries):
            args.usage_error(ONEWAY_NO_DESTINATION)
        if args.top < 1:
            args.usage_error("--top must be at least 1")
        if not args.debug:
            return _run_oneway(args)
        with _debug_logging(args.debug) as error_console:
            return _run_oneway(args, error_console=error_console)
    if args.command == "airports":
        return _run_airports(args)
    if args.command == "refresh-airports":
        return _run_refresh(args)
    parser.error(f"Unknown command {args.command!r}")
    return 2


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
