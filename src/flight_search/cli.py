"""Command-line interface."""

from __future__ import annotations

import argparse
import logging
import re
import signal
import sys
from collections.abc import Callable, Generator, Iterable, Mapping, Sequence
from contextlib import ExitStack, contextmanager
from copy import copy
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from threading import Event
from time import monotonic
from typing import ClassVar
from urllib.parse import urlsplit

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

from flight_search import market_compare, market_history, store
from flight_search.airports import (
    AirportDataError,
    build_city_groups,
    display_city,
    distance_km,
    load_airports,
)
from flight_search.config import (
    BUILT_IN_REGIONS,
    DEFAULT_COUNTRY,
    DEFAULT_CURRENCY,
    DEFAULT_HOME_AIRPORTS,
    DEFAULT_LANGUAGE,
    Region,
    SearchSettings,
)
from flight_search.destinations import (
    DestinationChoice,
    UnknownRegionError,
    resolve_regions,
    select_destinations,
)
from flight_search.detail import add_roundtrip_comparison
from flight_search.discover import DiscoveryAborted, plan_batches
from flight_search.fallbacks import Fallbacks, label
from flight_search.fli_api import (
    BudgetExceeded,
    normalize_stop_limit,
    validate_settings,
)
from flight_search.flight_id import normalize_flight_id
from flight_search.links import attach_links
from flight_search.market_comparison import (
    ComparisonBusy,
    comparison_slot,
    run_market_comparison,
)
from flight_search.market_comparison import (
    estimated_seconds as comparison_seconds,
)
from flight_search.oneway import (
    OnewayAborted,
    OnewayError,
    OnewayPlan,
    OnewayQuery,
    prepare_oneway,
    run_oneway,
)
from flight_search.oneway import uncached_requests as oneway_uncached_requests
from flight_search.render import (
    dump_json,
    format_window_line,
    market_comparison_payload,
    oneway_payload,
    render_best_per_city,
    render_market_comparison,
    render_oneway,
    render_results,
    results_payload,
)
from flight_search.roundtrip import (
    RoundtripQuery,
    prepare_roundtrip,
    uncached_requests,
)
from flight_search.search import run_search
from flight_search.search_setup import (
    AirlineError,
    SearchInputError,
    build_fallbacks,
    create_search_resources,
    log_fallback_summary,
)
from flight_search.settings_file import (
    PAID_PROVIDERS,
    ConfigError,
    ProviderSettings,
    Settings,
    apply_defaults,
    load,
)
from flight_search.store import (
    DEFAULT_CACHE_TTL,
    DEFAULT_STALE_AFTER,
    DurationError,
    FlightStore,
    StoreError,
    parse_stale_after,
)
from flight_search.transport import ProviderError
from flight_search.web_links import (
    WebLink,
    add_search_links,
    comparison_url,
    search_url,
)
from flight_search.windows import DepartureWindow, ReturnWindow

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
        "flight_search.store": "Cache",
        "flight_search.fallbacks": "Fallback",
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


# The terms of the browser's dialog for the phases of ``MarketComparisonJob``.
_COMPARISON_PHASES = {
    "searching": "Checking markets",
    "vendors": "Checking vendor prices",
    "roundtrip": "Checking round-trip prices",
}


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

    def on_phase(self) -> Callable[[str, int, int], None]:
        """Show the phases of a market comparison one after the other."""
        update = None

        def report(phase: str, done: int, total: int) -> None:
            nonlocal update
            if not done or update is None:
                self.stop()
                update = self.start(_COMPARISON_PHASES[phase], total)
            if done:
                update(done)

        return report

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
    "Destination regions (comma-separated), united with --countries and "
    "--add-dest: europe = Europe including Cyprus, the Greek islands and the "
    "Canaries, plus North Africa, Turkey and the Caucasus."
)
COUNTRIES_HELP = (
    "Destination countries by ISO code (comma-separated), united with --region "
    "and --add-dest, e.g. ES,IT,IL."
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
# The options that choose the destinations; their file values give way to any
# of them on the command line (see _drop_file_selection).
SELECTION_OPTIONS = frozenset({"dest", "countries", "region", "add_dest"})
DEST_CONFLICT = (
    "--dest cannot be combined with --region, --countries or --add-dest; "
    "use --add-dest to add airports to a region or countries."
)
NO_DESTINATION = (
    "{command} needs a destination: --region, --countries, --add-dest or --dest."
)
DESTINATION_COMMANDS = ("roundtrip", "oneway", "airports")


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


class _ReadOnlyComparison(argparse.BooleanOptionalAction):
    """``--dry-run`` or ``--stored``: the one named last turns the other off,
    so the command line also wins over the file's (ADR 0007)."""

    def __call__(self, parser, namespace, values, option_string=None):
        super().__call__(parser, namespace, values, option_string)
        if getattr(namespace, self.dest):
            other = "stored" if self.dest == "dry_run" else "dry_run"
            setattr(namespace, other, False)


# The config keys of the destination options, one per option (ADR 0016).
DESTINATION_KEYS = (
    "region",
    "countries",
    "add_dest",
    "dest",
    "exclude",
    "exclude_countries",
    "include_small",
)


def _add_destination_options(
    parser: argparse.ArgumentParser, regions: Mapping[str, Region], *, named: str
) -> None:
    """The destination options, alike for every command that chooses
    destinations (ADR 0016); ``regions`` are the known ones."""
    own = [name for name in regions if name not in BUILT_IN_REGIONS]
    region_help = REGION_HELP
    if own:
        region_help += f" From the config file: {', '.join(own)}."
    options: dict[str, dict] = {
        "region": {"action": _StoreGiven, "default": "", "help": region_help},
        "countries": {"action": _StoreGiven, "default": "", "help": COUNTRIES_HELP},
        "add_dest": {
            "action": _StoreGiven,
            "default": "",
            "help": (
                "Destination airport codes (comma-separated), united with --region "
                "and --countries; each is fetched alone."
            ),
        },
        "dest": {
            "action": _StoreGiven,
            "default": "",
            "help": (
                "Only these destination airport codes (comma-separated), each "
                "fetched alone; cannot be combined with --region, --countries or "
                "--add-dest."
            ),
        },
        "exclude": {
            "default": "",
            "help": "Additional destination airport codes to exclude (comma-separated).",
        },
        "exclude_countries": {"default": "", "help": EXCLUDE_COUNTRIES_HELP},
        "include_small": {
            "action": argparse.BooleanOptionalAction,
            "default": False,
            "help": INCLUDE_SMALL_HELP.format(named=named),
        },
    }
    for key in DESTINATION_KEYS:
        parser.add_argument(f"--{key.replace('_', '-')}", **options[key])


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
        default=SearchSettings().max_stops,
        help="ANY, 0/NON_STOP, 1/ONE_STOP or 2+ (default: %(default)s).",
    )
    _add_travel_and_market_options(parser)


def _add_travel_and_market_options(parser: argparse.ArgumentParser) -> None:
    travel_defaults = SearchSettings()
    parser.add_argument(
        "--cabin",
        default=travel_defaults.cabin,
        help="ECONOMY, PREMIUM_ECONOMY, BUSINESS or FIRST.",
    )
    parser.add_argument(
        "--adults", type=int, default=travel_defaults.adults, help="Number of adults."
    )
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
    parser: argparse.ArgumentParser, settings: Settings, *, marks_stale: bool = True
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
            # The folder in effect, $XDG_DATA_HOME included; % is argparse's.
            else f"Cache directory (default: {store.default_data_dir()}).".replace(
                "%", "%%"
            )
        ),
    )
    parser.add_argument(
        "--cache-ttl",
        default=DEFAULT_CACHE_TTL,
        # Short metavars keep each help on the line of its option.
        metavar="TTL",
        help=(
            "How old a cached answer may be to be reused, e.g. 30m, 12h, 2d or 0"
            " to disable (default: %(default)s)."
        ),
    )
    if marks_stale:
        parser.add_argument(
            "--stale-after",
            default=DEFAULT_STALE_AFTER,
            metavar="AGE",
            help="Mark prices older than this as stale, e.g. 6h or 2d (default: %(default)s).",
        )
    parser.add_argument(
        "--cache",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Use the cache; --no-cache neither reads nor writes it.",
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


def _non_negative_int(value: str) -> int:
    """A count of 0 or more, as ``max_requests`` in a provider table."""
    try:
        number = int(value)
    except ValueError:
        number = -1
    if number < 0:
        raise argparse.ArgumentTypeError(
            f"must be a whole number of 0 or more, not {value!r}"
        )
    return number


def _add_paid_provider_options(
    parser: argparse.ArgumentParser, settings: Settings
) -> None:
    """``--<provider>-<name>`` for each paid provider; the defaults come from
    the table ``[<provider>] <name>`` of the config file (ADR 0007)."""
    for provider in PAID_PROVIDERS:
        table = settings.providers[provider]
        name = label(provider)
        parser.add_argument(
            f"--{provider}-fallback",
            action=argparse.BooleanOptionalAction,
            default=table.fallback,
            help=(
                f"Ask {name} for an airport Google Flights answered empty, "
                f"when [{provider}] api_key is set (default: %(default)s)."
            ),
        )
        parser.add_argument(
            f"--{provider}-max-requests",
            type=_non_negative_int,
            default=table.max_requests,
            metavar="N",
            help=(
                f"Paid {name} requests per run and per deep search at most "
                "(default: %(default)s)."
            ),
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
    _add_quiet_option(parser)


def _add_quiet_option(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--quiet",
        action=argparse.BooleanOptionalAction,
        default=False,
        help="Disable progress output.",
    )


@dataclass(frozen=True, slots=True)
class WebAddress:
    """The configured browser address and its exact hostname (ADR 0009)."""

    url: str
    host: str


_HOST = re.compile(r"[a-z0-9][a-z0-9.-]*")
_WEB_URL_ERROR = (
    "--web-url (web_url) must be an HTTP address with a host and optional port."
)


def _web_address(value: str) -> WebAddress:
    try:
        address = urlsplit(value)
        host, port = (address.hostname or "").lower(), address.port
    except ValueError:
        raise ValueError(_WEB_URL_ERROR) from None
    authority = host if port is None else f"{host}:{port}"
    # Only host and port: Flask trusts every subdomain of a host that starts
    # with a dot, and the browser link appends its own query.
    if not _HOST.fullmatch(host) or value.lower().removesuffix("/") != (
        url := f"http://{authority}"
    ):
        raise ValueError(_WEB_URL_ERROR)
    return WebAddress(url, host)


def _add_web_url_option(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--web-url",
        metavar="URL",
        help="Address for opening results in the browser, including through a private forwarder.",
    )


# The file's destination keys apply wherever the destination options exist
# (ADR 0016), so oneway takes them like roundtrip; of the other keys of
# config.toml only these are its defaults (ADR 0007). Origins and every other
# key stay with roundtrip.
ONEWAY_CONFIG_KEYS = (
    *DESTINATION_KEYS,
    "airlines",
    "allow_codeshare",
    "max_requests",
    "cache_dir",
    "cache_ttl",
    "stale_after",
    "cache",
    "currency",
    "country",
    "language",
    "web_url",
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
    oneway = subparsers.add_parser(
        "oneway",
        help="Search one-way flights from any airports across a date range.",
        formatter_class=_DefaultsHelpFormatter,
    )
    oneway.add_argument(
        "--origin",
        dest="origins",
        required=True,
        help="Comma-separated origin airports, at most 10.",
    )
    _add_destination_options(
        oneway,
        settings.regions,
        named="--dest, --add-dest, a region's airports or --origin",
    )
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
    _add_paid_provider_options(oneway, settings)
    _add_run_options(
        oneway,
        verbose_help="Also print further flights of each city with full leg details.",
    )
    _add_web_url_option(oneway)
    apply_defaults(settings, {"oneway": oneway})
    return oneway


def _build_parser(settings: Settings | None = None) -> argparse.ArgumentParser:
    """The parser; ``settings`` from the config file add regions and defaults."""
    settings = settings or Settings()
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
    _add_destination_options(
        roundtrip,
        settings.regions,
        named="--dest, --add-dest, a region's airports or --origin",
    )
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
    _add_paid_provider_options(roundtrip, settings)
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

    compare = subparsers.add_parser(
        "compare-markets",
        help="Compare the prices of one found flight or pair in all markets.",
        formatter_class=_DefaultsHelpFormatter,
    )
    compare.add_argument(
        "outbound",
        metavar="FLIGHT",
        help=(
            "Flight ID of an earlier search, `flight` in its JSON: LH400@2027-03-05,"
            " with a connection LH1752@2027-03-05+OA60."
        ),
    )
    compare.add_argument(
        "returning",
        nargs="?",
        metavar="RETURN",
        help="Flight ID of the return flight, for a pair.",
    )
    compare.set_defaults(max_stops=SearchSettings().max_stops)
    _add_travel_and_market_options(compare)
    compare.add_argument(
        "--thorough",
        action=argparse.BooleanOptionalAction,
        default=False,
        help="Check each market twice.",
    )
    compare.add_argument(
        "--all-markets",
        action=argparse.BooleanOptionalAction,
        default=False,
        help="Check all markets even when the own market has no flight.",
    )
    compare.add_argument(
        "--dry-run",
        action=_ReadOnlyComparison,
        default=False,
        help="Estimate the comparison without sending requests.",
    )
    compare.add_argument(
        "--stored",
        action=_ReadOnlyComparison,
        default=False,
        help="Show the last complete stored comparison without sending requests.",
    )
    _add_output_and_cache_options(compare, settings, marks_stale=False)
    _add_quiet_option(compare)

    airports = subparsers.add_parser(
        "airports",
        help="List the airport dataset.",
        formatter_class=_DefaultsHelpFormatter,
    )
    _add_destination_options(
        airports, settings.regions, named="--dest, --add-dest or a region's airports"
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

    for subparser in (roundtrip, compare, web):
        _add_web_url_option(subparser)
    for subparser in (roundtrip, oneway, airports, compare):
        subparser.set_defaults(
            center=settings.home,
            regions=settings.regions,
            given=frozenset(),
            config_path=settings.path,
            # A usage error shows the usage of the command.
            usage_error=subparser.error,
        )
    apply_defaults(
        settings,
        {"roundtrip": roundtrip, "airports": airports, "compare-markets": compare},
    )
    web.set_defaults(web_url=roundtrip.get_default("web_url"), usage_error=web.error)
    return parser


def _drop_file_selection(args) -> None:
    """Let a destination choice on the command line replace the file's.

    Once the command line names any of the four selection options, the file's
    ``region``, ``countries``, ``dest`` and ``add_dest`` are dropped, so the
    command line's choice is not united with the file's (ADR 0007).
    """
    if args.given & SELECTION_OPTIONS:
        for name in SELECTION_OPTIONS - args.given:
            setattr(args, name, "")


def _dest_conflict(args) -> bool:
    """``dest`` together with another selection; a conflict exits 2 (ADR 0004).

    On the command line, ``--dest`` conflicts with any other selection option
    given, even an empty one, and an empty ``--dest`` with any of them. A
    ``dest`` of the file conflicts with the file's ``region``, ``countries``
    or ``add_dest``; a choice on the command line dropped all of them already.
    """
    if "dest" in args.given:
        return bool(args.given & (SELECTION_OPTIONS - {"dest"}))
    return bool(args.dest) and bool(args.region or args.countries or args.add_dest)


def _has_destination(args) -> bool:
    """Whether the selection options name anything once their lists are split."""
    return any(_csv(getattr(args, name)) for name in SELECTION_OPTIONS)


def _destination_choice(args) -> DestinationChoice:
    """The destination options as one choice; an unknown region raises
    ``UnknownRegionError``."""
    return DestinationChoice(
        regions=resolve_regions(_csv(args.region), args.regions),
        countries=frozenset(_csv_tuple(args.countries)),
        # --dest stands alone (DEST_CONFLICT), so both name the explicit airports.
        codes=(*_csv_tuple(args.dest), *_csv_tuple(args.add_dest)),
        exclude_codes=frozenset(_csv_tuple(args.exclude)),
        include_small=args.include_small,
        exclude_countries=frozenset(_csv_tuple(args.exclude_countries)),
    )


def _region_error(args, exc: UnknownRegionError) -> str:
    """The message of an unknown region, naming the file when it came from there."""
    if args.config_path is not None and "region" not in args.given:
        return f"{args.config_path}: 'region': {exc}"
    return str(exc)


def _destination_query(args) -> dict:
    """The destination options in the JSON ``query``, alike in both modes.

    ``regions`` are the chosen regions, None when none is chosen. The
    ``--dest`` codes keep the option's name ``dest``, because
    ``destinations`` already names every resolved target in the core.
    """
    return {
        "regions": list(_destination_choice(args).regions) or None,
        "countries": list(_csv_tuple(args.countries)) if args.countries else None,
        "dest": list(_csv_tuple(args.dest)) if args.dest else None,
        "added_destinations": (
            list(_csv_tuple(args.add_dest)) if args.add_dest else None
        ),
    }


def _build_settings(args) -> SearchSettings:
    return SearchSettings(
        cabin=args.cabin.upper(),
        max_stops=normalize_stop_limit(args.max_stops),
        adults=args.adults,
        currency=args.currency.upper(),
        country=args.country.upper() if args.country else None,
        language=args.language or None,
    )


def _web_link_reason(
    defaults: argparse.Namespace,
    cache: FlightStore,
    settings: SearchSettings,
    *,
    destination: DestinationChoice | None = None,
) -> str | None:
    """Whether the browser on this configuration can reproduce the CLI query."""
    try:
        browser_ttl = store.parse_cache_ttl(defaults.cache_ttl)
    except DurationError:
        return "The browser cache setting is invalid."
    if not (cache.active and defaults.cache and browser_ttl):
        return "The search and browser need an enabled cache."
    browser_dir = defaults.cache_dir or store.default_data_dir()
    if cache.path.parent.resolve() != browser_dir.resolve():
        return "The browser uses a different cache directory."
    browser_settings = _build_settings(defaults)
    if settings.currency != browser_settings.currency:
        return "The currency differs from the browser configuration."
    if settings.country != browser_settings.country:
        return "The market differs from the browser configuration."
    if destination is None:
        # A stored comparison is looked up by currency and market, not language.
        return None
    if cache.ttl > browser_ttl:
        return "The browser reads answers of a shorter cache lifetime."
    if settings.language != browser_settings.language:
        return "The language differs from the browser configuration."
    if destination.include_small != defaults.include_small:
        return "The small-airport setting differs from the browser configuration."
    if destination.exclude_codes != frozenset(_csv_tuple(defaults.exclude)):
        return "The excluded airports differ from the browser configuration."
    if destination.exclude_countries != frozenset(
        _csv_tuple(defaults.exclude_countries)
    ):
        return "The excluded countries differ from the browser configuration."
    return None


def _search_web_link(
    args,
    cache: FlightStore,
    settings: SearchSettings,
    destination: DestinationChoice,
    query: dict,
    departure: DepartureWindow,
    returning: ReturnWindow | None = None,
) -> WebLink | None:
    if args.web_url is None:
        return None
    reason = _web_link_reason(
        args.browser_defaults, cache, settings, destination=destination
    )
    if reason is not None:
        return WebLink(None, reason)
    return WebLink(search_url(args.web_url.url, query, departure, returning))


def _print_web_link(link: WebLink | None, console: Console) -> None:
    if link is None:
        return
    if link.url is not None:
        console.print(f"Open in browser: {escape(link.url)}", soft_wrap=True)
    elif link.reason is not None:
        console.print(
            f"Browser link unavailable. {escape(link.reason)}", soft_wrap=True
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
        destination=_destination_choice(args),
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
    if args.config_path is not None and "airlines" not in args.given:
        return f"{args.config_path}: 'airlines'"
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
    # The store of the run is closed however the run ends.
    with ExitStack() as resources:
        return _roundtrip_run(args, resources, error_console=error_console)


def _roundtrip_run(
    args, resources: ExitStack, *, error_console: Console | None = None
) -> int:
    started = monotonic()
    console = Console()
    error_console = error_console or Console(stderr=True)
    reporter = Reporter(console=error_console, quiet=args.quiet)

    airline_source = _airline_source(args)
    query_spec = _roundtrip_query(args)
    try:
        plan = prepare_roundtrip(
            query_spec,
            today=date.today(),
            airport_loader=load_airports,
            warn_unknown_origins=True,
            airline_source=airline_source,
        )
    except SearchInputError as exc:
        _print_warnings(error_console, exc.warnings)
        error_console.print(
            f"[bold red]Error:[/bold red] {escape(str(exc))}",
            soft_wrap=isinstance(exc, AirlineError),
        )
        return 2
    except (AirportDataError, ValueError) as exc:
        error_console.print(f"[bold red]Error:[/bold red] {escape(str(exc))}")
        return 2

    _print_warnings(error_console, plan.warnings)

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
    stale_after = _stale_after(args.stale_after, error_console)
    if stale_after is None:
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
    except StoreError as exc:
        _print_store_error(exc, error_console)
        return 2
    resources.callback(cache.close)
    fallbacks = _fallbacks(args, cache, error_console)
    try:
        # Like the browser: only the requests the cache cannot answer (ADR 0005).
        estimated = uncached_requests(plan, cache)
    except StoreError as exc:
        _print_store_error(exc, error_console)
        return 2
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

    # The paid requests close the run's log however it ends (ADR 0018).
    resources.callback(log_fallback_summary, fallbacks, logger)
    try:
        result = run_search(
            request,
            cache=cache,
            budget=budget,
            fallbacks=fallbacks,
            progress=reporter,
        )
    except KeyboardInterrupt:
        # run_discovery cancelled the queued requests; running ones have ended.
        error_console.print("[bold red]Cancelled.[/bold red]")
        return 130
    except DiscoveryAborted as exc:
        error_console.print(f"[bold red]Error:[/bold red] {escape(str(exc))}")
        return 2
    except StoreError as exc:
        _print_store_error(exc, error_console)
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
        if args.web_url is None:
            return 1

    pool_size = max(args.top, 100) if args.best_per_city else args.top
    itineraries = result.itineraries()
    pool = itineraries[:pool_size]
    logger.debug(
        "Ranked %d itineraries (kept %d for display)", len(itineraries), len(pool)
    )
    if not pool and result.stats.candidates:
        explanation = (
            f"No detailed results matched the search with {airline_filter}. "
            "Try adjusting the airline filter or choosing another date range."
            if airlines
            else "Calendar prices did not reproduce in detailed searches; try another date range."
        )
        error_console.print(
            f"[bold red]No itineraries confirmed.[/bold red] {explanation}"
        )
        if args.web_url is None:
            return 1

    attach_links(pool, settings)
    displayed = pool[: args.top]
    if pool and args.compare_roundtrip:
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
        except StoreError as exc:
            _print_store_error(exc, error_console)
            return 2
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
        **_destination_query(args),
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
    web_link = _search_web_link(
        args,
        cache,
        settings,
        query_spec.destination,
        query,
        depart_window,
        return_window,
    )
    if web_link is not None:
        add_search_links(payload, web_link)

    if args.output and not _write_output(payload, args.output, error_console):
        return 2

    if args.format == "json":
        dump_json(payload, console)
    elif pool:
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
            stale=store.stale_check(stale_after),
            show_roundtrip=args.compare_roundtrip,
            verbose=args.verbose,
        )
        if args.best_per_city:
            render_best_per_city(pool, console=console)
    if args.format == "text":
        _print_web_link(web_link, console)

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
    return 0 if pool else 1


def _oneway_query(args) -> OnewayQuery:
    """The query of ``oneway``; explicit codes are upper-cased here."""
    return OnewayQuery(
        origins=_csv_tuple(args.origins),
        start=args.start,
        end=args.end,
        depart_days=(args.depart_days,) if args.depart_days else (),
        destination=_destination_choice(args),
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


def _print_warnings(console: Console, warnings: Iterable[str]) -> None:
    """Print each warning; it may carry user text, so Rich markup is escaped."""
    for warning in warnings:
        console.print(f"[yellow]warning:[/yellow] {escape(warning)}")


def _fallbacks(args, cache: FlightStore, error_console: Console) -> Fallbacks | None:
    """The run's paid fallbacks; their warnings print like the other
    warnings. None for a dry run, which is an estimate and needs none
    (docs/behaviour.md, Paid fallbacks)."""
    if args.dry_run:
        return None
    return build_fallbacks(
        args.providers,
        cache,
        show=lambda message: _print_warnings(error_console, (message,)),
    )


def _print_cache_ttl_error(cache_ttl, exc: Exception, error_console: Console) -> None:
    error_console.print(
        f"[bold red]Error:[/bold red] --cache-ttl {escape(repr(cache_ttl))}: "
        f"{escape(str(exc))}",
        soft_wrap=True,
    )


def _stale_after(value: str, error_console: Console) -> timedelta | None:
    """The parsed ``--stale-after``, or None after printing its error."""
    try:
        return parse_stale_after(value)
    except DurationError as exc:
        error_console.print(
            f"[bold red]Error:[/bold red] --stale-after {escape(repr(value))}: "
            f"{escape(str(exc))}",
            soft_wrap=True,
        )
        return None


def _print_store_error(exc: StoreError, error_console: Console) -> None:
    # The message names the cache file; soft wrap keeps the path whole.
    error_console.print(
        f"[bold red]Error:[/bold red] {escape(str(exc))}", soft_wrap=True
    )


def _run_oneway(args, *, error_console: Console | None = None) -> int:
    # The store of the run is closed however the run ends.
    with ExitStack() as resources:
        return _oneway_run(args, resources, error_console=error_console)


def _oneway_run(
    args, resources: ExitStack, *, error_console: Console | None = None
) -> int:
    started = monotonic()
    console = Console()
    error_console = error_console or Console(stderr=True)
    reporter = Reporter(console=error_console, quiet=args.quiet)

    try:
        query_spec = _oneway_query(args)
        plan = prepare_oneway(
            query_spec,
            today=date.today(),
            airport_loader=load_airports,
            airline_source=_airline_source(args),
        )
    # Round trip catches SearchInputError, this path only OnewayError: a new
    # one-way input error must derive from OnewayError, or it escapes as a
    # traceback.
    except OnewayError as exc:
        _print_warnings(error_console, exc.warnings)
        error_console.print(
            f"[bold red]Error:[/bold red] {escape(str(exc))}", soft_wrap=True
        )
        return 2
    except AirportDataError as exc:
        error_console.print(f"[bold red]Error:[/bold red] {escape(str(exc))}")
        return 2

    stale_after = _stale_after(args.stale_after, error_console)
    if stale_after is None:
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
    except StoreError as exc:
        _print_store_error(exc, error_console)
        return 2
    resources.callback(cache.close)
    fallbacks = _fallbacks(args, cache, error_console)
    try:
        # Like the browser: only the fetches the cache cannot answer (ADR 0005).
        estimated = oneway_uncached_requests(plan, cache)
    except StoreError as exc:
        _print_store_error(exc, error_console)
        return 2

    _print_warnings(error_console, plan.warnings)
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

    # The paid requests close the run's log however it ends (ADR 0018).
    resources.callback(log_fallback_summary, fallbacks, logger)
    try:
        result = run_oneway(
            plan,
            cache=cache,
            budget=budget,
            fallbacks=fallbacks,
            progress=reporter,
        )
    except KeyboardInterrupt:
        # run_oneway cancelled the queued fetches; running ones have ended.
        error_console.print("[bold red]Cancelled.[/bold red]")
        return 130
    except OnewayAborted as exc:
        error_console.print(
            f"[bold red]Error:[/bold red] {escape(str(exc))}", soft_wrap=True
        )
        return 2
    except StoreError as exc:
        _print_store_error(exc, error_console)
        return 2
    except Exception as exc:
        logger.debug("Search failed", exc_info=True)
        error_console.print(f"[bold red]Error:[/bold red] {type(exc).__name__}: {exc}")
        return 2

    failed = [
        f"{failure.day.isoformat()} {','.join(failure.codes)}: {failure.message}"
        for failure in result.failures
    ]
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
        if args.web_url is None:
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
        **_destination_query(args),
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
    web_link = _search_web_link(
        args, cache, plan.settings, query_spec.destination, query, plan.window
    )
    if web_link is not None:
        add_search_links(payload, web_link)

    if args.output and not _write_output(payload, args.output, error_console):
        return 2

    if args.format == "json":
        dump_json(payload, console)
    elif shown:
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
            stale=store.stale_check(stale_after),
            verbose=args.verbose,
        )
    if args.format == "text":
        _print_web_link(web_link, console)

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
    return 0 if shown else 1


def _provider_settings(args, settings: Settings) -> dict[str, ProviderSettings]:
    """Each paid provider's table with the values of its options."""
    return {
        name: replace(
            settings.providers[name],
            fallback=getattr(args, f"{name}_fallback"),
            max_requests=getattr(args, f"{name}_max_requests"),
        )
        for name in PAID_PROVIDERS
    }


def _run_airports(args) -> int:
    console = Console()
    try:
        airports = load_airports()
    except AirportDataError as exc:
        console.print(f"[bold red]Error:[/bold red] {escape(str(exc))}")
        return 2
    selection = select_destinations(
        _destination_choice(args), airports=airports, center=args.center
    )
    error_console = Console(stderr=True)
    _print_warnings(error_console, selection.warnings)
    selected = selection.destinations
    table = Table(box=None)
    table.add_column("IATA", style="cyan")
    table.add_column("City")
    table.add_column("Country")
    table.add_column("Airport")
    # Distances need a centre; without ``home`` the column is left out.
    center = args.center
    if center is not None:
        table.add_column("km", justify="right")
    for airport in selected:
        cells = [airport.iata, display_city(airport), airport.country, airport.name]
        if center is not None:
            cells.append(f"{distance_km(airport, center):.0f}")
        table.add_row(*cells)
    console.print(f"{len(selected)} airports")
    console.print(table)
    return 0


CONFIGURED_COMMANDS = (*DESTINATION_COMMANDS, "web", "compare-markets")


def _browser_defaults(parser: argparse.ArgumentParser) -> argparse.Namespace:
    # The browser takes the roundtrip defaults (ADR 0007). Its initial dates
    # cover fourteen days and roll daily.
    today = date.today()
    return parser.parse_args(
        [
            "roundtrip",
            "--start",
            today.isoformat(),
            "--end",
            (today + timedelta(days=13)).isoformat(),
        ]
    )


def _run_web(
    parser: argparse.ArgumentParser,
    port: int,
    providers: Mapping[str, ProviderSettings],
    config_file: Path | None,
    *,
    web_address: WebAddress | None,
) -> int:
    from waitress import serve

    from flight_search.web import create_app

    if not 1 <= port <= 65535:
        parser.error("--port must be between 1 and 65535")

    defaults = _browser_defaults(parser)
    # The form may open without a destination, so only a conflict or an
    # unknown region stops the start.
    if _dest_conflict(defaults):
        parser.error(DEST_CONFLICT)
    try:
        query = _roundtrip_query(defaults)
    except UnknownRegionError as exc:
        parser.error(_region_error(defaults, exc))
    try:
        app = create_app(
            query,
            known_regions=defaults.regions,
            cache_dir=defaults.cache_dir,
            cache_ttl=defaults.cache_ttl,
            stale_after=defaults.stale_after,
            cache_enabled=defaults.cache,
            rolling_dates=True,
            # The paid providers have no form field (docs/behaviour.md,
            # Paid fallbacks).
            providers=providers,
            config_file=config_file,
            web_host=web_address.host if web_address else None,
        )
    except DurationError as exc:
        # The message names the config key, the only way into the server.
        parser.error(str(exc))
    console = Console()
    console.print(f"Open http://127.0.0.1:{port} in your browser.")
    if web_address is not None:
        console.print(f"Configured browser address: {escape(web_address.url)}")
    # A configured host only changes which requests the app answers (ADR 0009).
    # A page load fetches its modules one by one (ADR 0011) while /api/status
    # waits for the providers' balances; more threads than the browser's six
    # connections keep those requests from queueing.
    serve(app, host="127.0.0.1", port=port, threads=8)
    return 0


def _check_destination(args) -> None:
    """The same steps for every command that chooses destinations (ADR 0016);
    a failing step is a usage error."""
    _drop_file_selection(args)
    if _dest_conflict(args):
        args.usage_error(DEST_CONFLICT)
    if not _has_destination(args):
        args.usage_error(NO_DESTINATION.format(command=args.command))
    try:
        _destination_choice(args)
    except UnknownRegionError as exc:
        args.usage_error(_region_error(args, exc))


@contextmanager
def _comparison_interrupts(cancel: Event) -> Generator[None]:
    def interrupt(_signum, _frame):
        cancel.set()

    handlers = (signal.SIGINT, signal.SIGTERM)
    previous = {handler: signal.signal(handler, interrupt) for handler in handlers}
    try:
        yield
    finally:
        for handler, original in previous.items():
            signal.signal(handler, original)


def _show_market_comparison(
    payload: dict, args, *, stderr: Console, web_link: WebLink | None = None
) -> int:
    summary = market_comparison_payload(payload)
    if web_link is not None:
        summary = {**summary, **web_link.fields()}
    if args.output and not _write_output(summary, args.output, stderr):
        return 2
    console = Console()
    if args.format == "json":
        dump_json(summary, console)
    else:
        render_market_comparison(payload, console)
        _print_web_link(web_link, console)
        if error := payload.get("error"):
            stderr.print(escape(error))
    status = payload.get("status")
    return 130 if status == "cancelled" else 2 if status == "error" else 0


def _run_market_comparison(args) -> int:
    stderr = Console(stderr=True)
    settings = _build_settings(args)
    try:
        validate_settings(settings)
        outbound_id = normalize_flight_id(args.outbound)
        return_id = normalize_flight_id(args.returning) if args.returning else None
        if args.concurrency < 1 or args.max_requests < 0:
            raise ValueError(
                "Choose a positive concurrency and a non-negative --max-requests."
            )
        history, _ = create_search_resources(
            cache_dir=args.cache_dir,
            cache_ttl=args.cache_ttl,
            cache_enabled=args.cache,
            request_limit=args.max_requests,
        )
    except (ValueError, StoreError, OverflowError) as exc:
        stderr.print(escape(str(exc)))
        return 2

    def browser_link() -> WebLink | None:
        if args.web_url is None:
            return None
        reason = _web_link_reason(args.browser_defaults, history, settings)
        if reason is not None:
            return WebLink(None, reason)
        return WebLink(
            comparison_url(args.web_url.url, outbound_id, return_id, settings)
        )

    try:
        if args.stored:
            stored = market_history.stored_comparison_by_id(
                history, outbound_id, return_id, settings
            )
            if stored is None:
                stderr.print("No stored comparison for these flights.")
                return 1
            return _show_market_comparison(
                stored, args, stderr=stderr, web_link=browser_link()
            )
        outbound = market_history.cached_flight(history, outbound_id, settings)
        returning = (
            market_history.cached_flight(history, return_id, settings)
            if return_id
            else None
        )
        if outbound is None or (return_id and returning is None):
            missing = outbound_id if outbound is None else return_id
            stderr.print(
                escape(
                    f"Flight {missing} is not in the cache. Search for its route first."
                )
            )
            return 1
        target = market_compare.target_for_flights(
            outbound,
            returning,
            adults=settings.adults,
        )
        plan = market_compare.plan_market_comparison(
            target,
            market_compare.load_markets(),
            thorough=args.thorough,
        )
        if args.dry_run:
            seconds = comparison_seconds(plan.vendor_requests)
            estimate = {
                "requests": plan.requests,
                "booking_pages": plan.vendor_requests,
                "estimated_seconds": seconds,
                "booking_pages_max": plan.vendor_requests_max,
                "over_limit": plan.requests > args.max_requests,
            }
            if args.output and not _write_output(estimate, args.output, stderr):
                return 2
            if args.format == "json":
                dump_json(estimate, Console())
            else:
                pages, duration = str(plan.vendor_requests), str(round(seconds / 60))
                if (most := plan.vendor_requests_max) > plan.vendor_requests:
                    pages += f" to {most}"
                    duration += f" to {round(comparison_seconds(most) / 60)}"
                Console().print(
                    f"Up to {plan.requests} search requests and {pages} booking pages. "
                    f"Estimated duration: {duration} minutes."
                )
            return 0
        if plan.requests > args.max_requests:
            stderr.print(
                f"Comparison needs {plan.requests} search requests, above --max-requests {args.max_requests}."
            )
            return 2
        cancel = Event()
        reporter = Reporter(console=stderr, quiet=args.quiet)
        web_link = None
        with comparison_slot(history), _comparison_interrupts(cancel):
            try:
                outcome = run_market_comparison(
                    plan,
                    settings,
                    history=history,
                    started_at=datetime.now(UTC),
                    concurrency=args.concurrency,
                    thorough=args.thorough,
                    all_markets=args.all_markets,
                    cancel=cancel,
                    on_phase=reporter.on_phase(),
                    settle=cancel.is_set,
                    vendor_forms=False,
                )
            finally:
                reporter.stop()
            payload = outcome.payload
            if (
                outcome.status == "done"
                and payload.get("winner")
                and not payload.get("shopping_error")
                and payload.get("history_save_failed") is False
            ):
                web_link = browser_link()
        return _show_market_comparison(payload, args, stderr=stderr, web_link=web_link)
    except (StoreError, ComparisonBusy) as exc:
        stderr.print(escape(str(exc)))
        return 2
    finally:
        history.close()


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    # The subcommand is the first word that is not an option; the config file
    # is read only for the commands it configures (ADR 0007), so
    # --help and --version work with a broken file.
    command = next((arg for arg in argv if not arg.startswith("-")), None)
    try:
        settings = load() if command in CONFIGURED_COMMANDS else Settings()
        parser = _build_parser(settings)
    except ConfigError as exc:
        _build_parser().error(str(exc))
    args = parser.parse_args(argv)
    if getattr(args, "web_url", None) is not None:
        try:
            args.web_url = _web_address(args.web_url)
        except ValueError as exc:
            args.usage_error(str(exc))
        if args.command != "web":
            args.browser_defaults = _browser_defaults(parser)
    if args.command == "web":
        with _debug_logging(args.debug):
            return _run_web(
                parser,
                args.port,
                settings.providers,
                settings.path,
                web_address=args.web_url,
            )
    if args.command in DESTINATION_COMMANDS:
        _check_destination(args)
    if args.command in ("roundtrip", "oneway"):
        args.providers = _provider_settings(args, settings)
    if args.command == "roundtrip":
        if not args.debug:
            return _run_roundtrip(args)
        with _debug_logging(args.debug) as error_console:
            return _run_roundtrip(args, error_console=error_console)
    if args.command == "oneway":
        if args.top < 1:
            args.usage_error("--top must be at least 1")
        if not args.debug:
            return _run_oneway(args)
        with _debug_logging(args.debug) as error_console:
            return _run_oneway(args, error_console=error_console)
    if args.command == "compare-markets":
        return _run_market_comparison(args)
    if args.command == "airports":
        return _run_airports(args)
    parser.error(f"Unknown command {args.command!r}")
    return 2


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
