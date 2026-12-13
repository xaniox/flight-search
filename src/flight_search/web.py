"""Local browser adapter for the round-trip and one-way searches."""

from __future__ import annotations

import importlib.metadata
import logging
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from threading import Event, Lock, Thread
from time import monotonic
from typing import Any
from uuid import uuid4

from flask import Flask, jsonify, redirect, request
from werkzeug.exceptions import RequestEntityTooLarge, SecurityError

from flight_search import fli_api, market_compare, oneway, roundtrip, search_setup
from flight_search import store as flight_store
from flight_search.airports import AirportDataError, load_airports
from flight_search.combine import StaleCheck
from flight_search.config import Region, SearchSettings
from flight_search.deep_search import (
    DeepSearchError,
    UnknownCity,
    deep_search_choices,
    plan_deep_search,
)
from flight_search.destinations import resolve_regions, unknown_code_message
from flight_search.fallbacks import PAID_CLIENTS, Fallbacks, label
from flight_search.fli_api import RequestBudget
from flight_search.leg_options import SearchCancelled
from flight_search.oneway import (
    OnewayPlan,
    OnewayQuery,
    OnewayResult,
    prepare_oneway,
    run_oneway,
)
from flight_search.result_view import build_oneway_view, build_roundtrip_matrix
from flight_search.roundtrip import RoundtripPlan, RoundtripQuery, prepare_roundtrip
from flight_search.search import FetchFailed, SearchResult, run_search
from flight_search.search_setup import log_fallback_summary
from flight_search.settings_file import PAID_PROVIDERS, ProviderSettings
from flight_search.store import (
    DEFAULT_CACHE_TTL,
    DEFAULT_STALE_AFTER,
    DurationError,
    FlightStore,
    StoreError,
    parse_cache_ttl,
    parse_stale_after,
)
from flight_search.transport import ProviderError
from flight_search.web_results import (
    OutboundProjection,
    confirmed_pairs,
    pair_payload,
    pending_by_city,
    project_outbound_choices,
)

logger = logging.getLogger(__name__)

# The fields of the request body and of the defaults carry the names of the
# shareable link (ADR 0007); the core keeps its own names.
_LIST_FIELDS = frozenset({"origin", "depart_days", "return_days", "airlines"})
_TIME_FIELDS = frozenset(
    {"depart_after", "depart_before", "return_depart_after", "return_arrive_before"}
)
_INT_FIELDS = frozenset({"min_nights", "max_nights"})
# The destination fields; a missing one takes its default (ADR 0007). They
# unite like the CLI's --region, --countries and --add-dest (ADR 0016); the
# browser has no exclusive --dest.
_DESTINATION_FIELDS = frozenset({"region", "countries", "dest"})
# Body names whose core attribute has another name.
_CORE_NAME = {"origin": "origins", "airlines": "airline_codes"}
_ROUNDTRIP_FIELDS = _INT_FIELDS | {
    "return_days",
    "return_depart_after",
    "return_arrive_before",
}


class _SearchRun:
    """Thread-safe progress and terminal outcome for one search."""

    def __init__(
        self,
        plan: RoundtripPlan | OnewayPlan,
        search_type: str,
        per_city: int,
        max_requests: int,
    ) -> None:
        self._lock = Lock()
        self.loading = Lock()
        self.cancel = Event()
        self.plan = plan
        self.type = search_type
        self.per_city = per_city
        self.max_requests = max_requests
        self._actions: dict[str, dict] = {}
        self._action_cancels: dict[str, Event] = {}
        self.comparison: dict[str, Any] | None = None
        self._comparison_cancel: Event | None = None
        self.result: SearchResult | OnewayResult | None = None
        self._outbound: OutboundProjection | None = None
        self._revision = 0
        self._state: dict[str, Any] = {
            "status": "running",
            "type": self.type,
            "phase": "Preparing",
            "done": 0,
            "total": 0,
        }

    def request_cancel(self) -> str:
        with self._lock:
            status = self._state["status"]
            if status == "running":
                self.cancel.set()
                return "cancelling"
            return status

    def start(self, description: str, total: int) -> Callable[[int], None]:
        with self._lock:
            self._state.update(phase=description, done=0, total=total)

        def update(done: int) -> None:
            with self._lock:
                self._state["done"] = done

        return update

    def stop(self) -> None:
        pass

    def discovered(self, failures: Sequence[str]) -> None:
        if failures:
            with self._lock:
                self._state["discovery_failures"] = len(failures)

    def finish(
        self,
        *,
        outbound: OutboundProjection | None = None,
        result_source: SearchResult | OnewayResult | None = None,
        **state,
    ) -> None:
        with self._lock:
            if self.cancel.is_set() or state["status"] == "cancelled":
                logger.debug("Search cancelled (%s)", self.type)
                self._state = {"status": "cancelled", "type": self.type}
                return
            if "result" in state:
                self._stamp_result(state["result"])
            self._state = {**state, "type": self.type}
            self._outbound = outbound
            self.result = result_source

    def begin_action(self, city_key: str, total: int) -> Event | None:
        """Mark a deep search of the city as running; None if one runs already."""
        with self._lock:
            if self._actions.get(city_key, {}).get("status") == "running":
                return None
            cancel = Event()
            self._actions[city_key] = {"status": "running", "done": 0, "total": total}
            self._action_cancels[city_key] = cancel
            return cancel

    def action_progress(self, city_key: str, done: int) -> None:
        with self._lock:
            self._actions[city_key]["done"] = done

    def cancel_action(self, city_key: str) -> bool:
        with self._lock:
            if self._actions.get(city_key, {}).get("status") != "running":
                return False
            self._action_cancels[city_key].set()
            return True

    def end_action(
        self,
        city_key: str,
        status: str,
        merged=None,
        payload: dict | None = None,
        outbound: OutboundProjection | None = None,
        error: str | None = None,
        warnings: tuple[str, ...] | None = None,
    ) -> None:
        """Publish the merged result together with the final state of the job."""
        with self._lock:
            action = {**self._actions[city_key], "status": status}
            if error is not None:
                action["error"] = error
            if payload is not None:
                before = _city_row_ids(self._state["result"], city_key)
                action["new"] = len(_city_row_ids(payload, city_key) - before)
                self._stamp_result(payload)
                self._state = {**self._state, "result": payload}
                if warnings is not None:
                    self._state["warnings"] = warnings
                self._outbound = outbound
                self.result = merged
            self._actions[city_key] = action

    def begin_comparison(
        self,
        target: dict,
        total: int,
        requests: int,
        vendor_requests: int,
        estimated_seconds: int,
        *,
        passes: int = 1,
        currency: str | None = None,
    ) -> Event | None:
        """Start the run's one market comparison; None if one runs already."""
        with self._lock:
            if self.comparison and self.comparison["status"] == "running":
                return None
            cancel = Event()
            self.comparison = {
                "status": "running",
                "target": target,
                "currency": currency,
                "phase": "searching",
                "search": {"done": 0, "total": total},
                "vendors": {"done": 0, "total": 0},
                "vendor_requests": vendor_requests,
                "estimated_seconds": estimated_seconds,
                "passes": passes,
                "vendor_error": None,
                "requests": requests,
                "markets": [],
                "winner": None,
                "error": None,
                "started_at": datetime.now(UTC).isoformat(),
            }
            self._comparison_cancel = cancel
            return cancel

    def comparison_phase(self, phase: str, done: int, total: int) -> None:
        """Record the progress of the shopping or vendor phase."""
        with self._lock:
            if self.comparison is None or self.comparison["status"] != "running":
                return
            self.comparison["phase"] = phase
            if phase == "searching":
                self.comparison["search"] = {"done": done, "total": total}
            elif phase == "vendors":
                self.comparison["vendors"] = {"done": done, "total": total}

    def comparison_update(self, market: dict) -> None:
        """Replace the row of the same market, or append a new market."""
        with self._lock:
            if self.comparison is None or self.comparison["status"] != "running":
                return
            markets = self.comparison["markets"]
            for index, existing in enumerate(markets):
                if existing.get("code") == market.get("code"):
                    markets[index] = market
                    break
            else:
                markets.append(market)

    def comparison_finish(self, payload: dict) -> None:
        """Record the terminal state built by ``comparison_payload``."""
        with self._lock:
            if self.comparison is None:
                return
            self.comparison.update(payload)
            now = payload.get("checked_at") or datetime.now(UTC).isoformat()
            self.comparison["checked_at"] = now
            self.comparison["finished_at"] = now

    def settle_comparison(self) -> bool:
        """Close the comparison to cancels; True when a cancel came first.

        The end status is fixed here, so a cancel arriving later gets 409 and
        browser and history show the same status.
        """
        with self._lock:
            cancel = self._comparison_cancel
            self._comparison_cancel = None
            return cancel is not None and cancel.is_set()

    def cancel_comparison(self) -> bool:
        """Ask the running comparison to stop; False when none is running."""
        with self._lock:
            if (
                self.comparison is None
                or self.comparison["status"] != "running"
                or self._comparison_cancel is None
            ):
                return False
            self._comparison_cancel.set()
            return True

    @property
    def outbound_projection(self) -> OutboundProjection | None:
        """The stored return combinations behind the browser's option IDs."""
        with self._lock:
            return self._outbound

    @property
    def query(self) -> dict:
        """The run parameters the browser shows, read from the plan."""
        return {
            "start": self.plan.start.isoformat(),
            "end": self.plan.end.isoformat(),
            "origins": list(self.plan.origins),
        }

    def _stamp_result(self, payload: dict) -> None:
        self._revision += 1
        payload.update(revision=self._revision, type=self.type, query=self.query)

    def booking_url(self, outbound_id: str, return_id: str) -> str | None:
        with self._lock:
            projection = self._outbound
        if projection is None:
            return None
        return projection.booking_url(outbound_id, return_id)

    def snapshot(self) -> dict:
        with self._lock:
            state = self._state.copy()
            if "result" in state:
                state["result"] = {
                    **state["result"],
                    "actions": {
                        key: action.copy() for key, action in self._actions.items()
                    },
                }
            if self.comparison is not None:
                state["comparison"] = {
                    **self.comparison,
                    "markets": [market.copy() for market in self.comparison["markets"]],
                }
            return state


def _city_row_ids(payload: dict, city_key: str) -> set[str]:
    return {
        row["id"]
        for city in payload["cities"]
        if city["key"] == city_key
        for row in city["rows"]
    }


def _oneway_warnings(result: OnewayResult) -> tuple[str, ...]:
    """The warnings of a one-way run: its failures as they are now.

    The warnings of the plan went with the estimate (ADR 0016, decision 5).
    """
    if not result.failures:
        return ()
    return (
        f"{len(result.failures)} one-way requests failed. Results may be incomplete.",
    )


def _result_payload(result, plan: RoundtripPlan, stale: StaleCheck):
    """The browser payload of a search result and its booking projection."""
    settings, per_city = plan.request.settings, plan.request.per_city
    pairs = confirmed_pairs(result, settings)
    payload = pair_payload(pairs, stale)
    outbound = (
        project_outbound_choices(result, stale)
        if isinstance(result, SearchResult)
        else OutboundProjection(settings, stale)
    )
    payload["outbound_choices"] = outbound.payload()
    payload["per_city"] = per_city
    payload["currency"] = settings.currency
    payload["adults"] = settings.adults
    payload["pending"] = (
        pending_by_city(result) if isinstance(result, SearchResult) else {}
    )
    if isinstance(result, SearchResult):
        payload.update(
            build_roundtrip_matrix(result, pairs, start=plan.start, end=plan.end)
        )
    return payload, outbound


def _city_name(payload: dict, city_key: str) -> str:
    return next(
        (city["name"] for city in payload["cities"] if city["key"] == city_key),
        city_key,
    )


# The field of a core error in the form; the destination picker `destination`
# stands for the three destination fields (ADR 0012).
_FORM_FIELD = {"origins": "origin", "airline_codes": "airlines"}


def _plan_settings(plan: RoundtripPlan | OnewayPlan) -> SearchSettings:
    return plan.settings if isinstance(plan, OnewayPlan) else plan.request.settings


def _close_quietly(store: FlightStore) -> None:
    """Close a job's store where another error or state is the answer already."""
    try:
        store.close()
    except Exception:
        logger.exception("Closing the cache failed")


def _estimated_seconds(vendor_requests: int) -> int:
    """The expected browser time at the reference machine's ~0.7 pages/s."""
    return max(1, round(vendor_requests / 0.7) + 60)


def _plan_concurrency(plan: RoundtripPlan | OnewayPlan) -> int:
    """The search run's ``--concurrency``, also used by a comparison."""
    if isinstance(plan, OnewayPlan):
        return plan.concurrency
    return max(1, plan.request.concurrency)


def _flag(value: object) -> bool:
    """Read a JSON boolean or a query-string flag."""
    return value in (True, 1, "1", "true", "True", "on", "yes")


# The adult range Google Flights accepts for one booking.
MIN_ADULTS = 1
MAX_ADULTS = 9


def _adults_field(value: object, default: int) -> int:
    """A whole number in the booking range; missing means the run's count."""
    if value is None:
        return default
    if isinstance(value, str) and value.strip().isascii() and value.strip().isdigit():
        adults = int(value.strip())
    elif type(value) is int:
        adults = value
    else:
        adults = None
    if adults is None or not MIN_ADULTS <= adults <= MAX_ADULTS:
        raise ValueError(
            f"adults must be a whole number from {MIN_ADULTS} to {MAX_ADULTS}."
        )
    return adults


def _input_error(exc: ValueError) -> dict[str, str]:
    """The answer to invalid input: its text and, if known, the form field.

    The client shows only the text, so the warnings found so far (an unknown
    code that left the selection empty) join it.
    """
    warnings = getattr(exc, "warnings", ())
    answer = {"error": " ".join((str(exc), *(f"{w}." for w in warnings)))}
    field = getattr(exc, "field", None)
    if field:
        answer["field"] = _FORM_FIELD.get(field, field)
    return answer


def _json_defaults(defaults: RoundtripQuery) -> dict:
    """The form defaults under the names of the request body."""
    fields = {
        name: getattr(defaults, name)
        for name in _TIME_FIELDS | _INT_FIELDS | {"start", "end", "allow_codeshare"}
    }
    for name in _LIST_FIELDS:
        fields[name] = [
            token
            for value in getattr(defaults, _CORE_NAME.get(name, name))
            for token in value.replace(",", " ").split()
        ]
    fields["airlines"] = [code.upper() for code in fields["airlines"]]

    choice = defaults.destination
    return {
        **fields,
        "region": list(choice.regions),
        "countries": sorted(choice.countries),
        "dest": list(dict.fromkeys(code.upper() for code in choice.codes)),
    }


def _parse_fields(
    fields: dict,
    defaults: RoundtripQuery,
    known_regions: Mapping[str, Region],
    *,
    search_type: str,
) -> RoundtripQuery:
    changes = {}
    for name, value in fields.items():
        if search_type == "oneway" and name in _ROUNDTRIP_FIELDS:
            raise ValueError(f"Unknown search field: {name}.")
        if name in _LIST_FIELDS or name in _DESTINATION_FIELDS:
            if not isinstance(value, list) or not all(
                isinstance(item, str) and item.strip() for item in value
            ):
                raise ValueError(f"{name} must be a list of non-empty strings.")
            changes[_CORE_NAME.get(name, name)] = tuple(item.strip() for item in value)
        elif name in {"start", "end"}:
            if not isinstance(value, str) or not value:
                raise ValueError(f"{name} must be a date string.")
            changes[name] = value
        elif name in _TIME_FIELDS:
            if value is not None and not isinstance(value, str):
                raise ValueError(f"{name} must be a time string or null.")
            changes[name] = value
        elif name in _INT_FIELDS:
            if type(value) is not int or value < 0:
                raise ValueError(f"{name} must be a non-negative integer.")
            changes[name] = value
        elif name == "allow_codeshare":
            if not isinstance(value, bool):
                raise ValueError(f"{name} must be true or false.")
            changes[name] = value
        else:
            raise ValueError(f"Unknown search field: {name}.")

    if "origins" in changes:
        changes["origins"] = tuple(
            dict.fromkeys(code.upper() for code in changes["origins"])
        )
    if _DESTINATION_FIELDS & changes.keys():
        # A field left out keeps the default's part; excludes and include_small
        # stay those of the config.
        choice = defaults.destination
        if "region" in changes:
            choice = replace(
                choice, regions=resolve_regions(changes.pop("region"), known_regions)
            )
        if "countries" in changes:
            countries = changes.pop("countries")
            choice = replace(choice, countries=frozenset(c.upper() for c in countries))
        if "dest" in changes:
            codes = changes.pop("dest")
            choice = replace(
                choice, codes=tuple(dict.fromkeys(c.upper() for c in codes))
            )
        changes["destination"] = choice
    return replace(defaults, **changes)


def _oneway_query(query: RoundtripQuery) -> OnewayQuery:
    """The one-way query of a parsed form."""
    return OnewayQuery(
        origins=query.origins,
        start=query.start,
        end=query.end,
        depart_days=query.depart_days,
        destination=query.destination,
        center=query.center,
        depart_after=query.depart_after,
        depart_before=query.depart_before,
        airline_codes=query.airline_codes,
        allow_codeshare=query.allow_codeshare,
        settings=query.settings,
        batch_size=query.batch_size,
        concurrency=query.concurrency,
    )


def _checked_duration(
    key: str, parse: Callable[[str], timedelta], value: str
) -> timedelta:
    """``parse(value)``; its DurationError names the config key."""
    try:
        return parse(value)
    except DurationError as exc:
        raise DurationError(f"{key} {value!r}: {exc}") from exc


def _shown_path(path: Path | None) -> str | None:
    """``path`` with ``~`` for the home directory; None without a file."""
    if path is None:
        return None
    try:
        return f"~/{path.relative_to(Path.home()).as_posix()}"
    except ValueError:
        return str(path)


def _provider_status(
    name: str, settings: ProviderSettings, *, cache_enabled: bool
) -> dict[str, Any]:
    """A paid provider's row of ``/api/status``; an active one is asked for
    its balance now. Neither the row nor the log names the key or the URL."""
    # A run asks its store about the cache; the menu asks the server's setting.
    reason = search_setup.off_reason(settings) or (
        None if cache_enabled else "no_cache"
    )
    balance = error = checked_at = None
    if reason is None:
        checked_at = datetime.now(UTC).isoformat()
        try:
            # Raises ProviderError naming neither the key nor the URL.
            balance = PAID_CLIENTS[name].balance(settings.api_key or "")
        except ProviderError as exc:
            error = "key_rejected" if exc.key_rejected else "unavailable"
            logger.warning("Balance unavailable: %s", exc)
    return {
        "name": name,
        "label": label(name),
        "state": "off" if reason else "on",
        "off_reason": reason,
        "max_requests": settings.max_requests,
        "balance": balance,
        "balance_error": error,
        "checked_at": checked_at,
    }


def create_app(
    defaults: RoundtripQuery,
    *,
    known_regions: Mapping[str, Region],
    search_runner=run_search,
    airport_loader=load_airports,
    cache_dir: Path | None = None,
    cache_ttl: str = DEFAULT_CACHE_TTL,
    stale_after: str = DEFAULT_STALE_AFTER,
    cache_enabled: bool = True,
    rolling_dates: bool = False,
    providers: Mapping[str, ProviderSettings] | None = None,
    config_file: Path | None = None,
) -> Flask:
    """Create the loopback application and its in-process search registry.

    An invalid ``cache_ttl`` or ``stale_after`` raises ``store.DurationError``
    naming the key here, before any search. ``providers`` are the paid
    providers' settings from the config file; the form has no field for them
    (docs/behaviour.md, Paid fallbacks). ``config_file`` is the file they came
    from, None without one; the menu shows it.
    """
    providers = dict(providers or {})
    # Each job parses cache_ttl again; checked here, a bad value stops the start.
    cache_age = _checked_duration("cache_ttl", parse_cache_ttl, cache_ttl)
    stale_age = _checked_duration("stale_after", parse_stale_after, stale_after)
    # Each job's store is on only with a lifetime that keeps a price, as
    # FlightStore.active decides; the menu shows that state.
    cache_on = cache_enabled and cache_age > timedelta(0)
    # What the menu shows as settings holds from the server's start.
    server_settings = {
        "cache_enabled": cache_on,
        "cache_ttl_seconds": int(cache_age.total_seconds()) if cache_on else None,
        "stale_after_seconds": int(stale_age.total_seconds()),
        "config_file": _shown_path(config_file),
    }
    version = importlib.metadata.version("flight-search")

    def stale() -> StaleCheck:
        """The stale check of a result built now."""
        return flight_store.stale_check(stale_age)

    app = Flask(__name__, static_folder="web_assets", static_url_path="/assets")
    app.config.update(
        MAX_CONTENT_LENGTH=16 * 1024, TRUSTED_HOSTS=["localhost", "127.0.0.1"]
    )
    known_regions = dict(known_regions)
    default_fields = _json_defaults(defaults)
    runs: dict[str, _SearchRun] = {}
    runs_lock = Lock()
    comparison_lock = Lock()
    comparison_owner: str | None = None
    if rolling_dates:
        window = date.fromisoformat(defaults.end) - date.fromisoformat(defaults.start)

    def current_defaults(today: date) -> RoundtripQuery:
        if not rolling_dates:
            return defaults
        return replace(
            defaults,
            start=today.isoformat(),
            end=(today + window).isoformat(),
        )

    def same_origin() -> bool:
        origin = request.headers.get("Origin")
        return origin is None or origin == request.host_url.rstrip("/")

    @app.errorhandler(RequestEntityTooLarge)
    def oversized_request(_error):
        return jsonify(error="Search request is too large."), 413

    @app.errorhandler(SecurityError)
    def untrusted_host(_error):
        return jsonify(error="Use the local flight-search address."), 400

    @app.get("/")
    def index():
        return app.send_static_file("index.html")

    @app.get("/api/catalogs")
    def catalogs():
        try:
            airports = airport_loader(include_small=True)
        except AirportDataError as exc:
            return jsonify(error=str(exc)), 500

        query_defaults = current_defaults(date.today())
        return jsonify(
            airports=[
                {"code": a.iata, "name": a.name, "city": a.city, "country": a.country}
                for a in airports
            ],
            regions=list(known_regions),
            countries=sorted({airport.country for airport in airports}),
            airlines=[
                {"code": code, "name": name} for code, name in fli_api.airlines()
            ],
            # The core's words per picker form field; the browser fills in a
            # chosen code no catalog knows (ADR 0012, ADR 0016).
            unknown_code_messages={
                "countries": unknown_code_message("country", "{code}"),
                "dest": unknown_code_message("destination", "{code}"),
                "airlines": search_setup.unknown_airline_message("{code}"),
            },
            defaults={
                **default_fields,
                "start": query_defaults.start,
                "end": query_defaults.end,
            },
        )

    @app.get("/api/status")
    def status():
        # The balances are asked on every call, the providers at the same time.
        with ThreadPoolExecutor(max_workers=len(PAID_PROVIDERS)) as pool:
            rows = list(
                pool.map(
                    lambda name: _provider_status(
                        name,
                        providers.get(name, ProviderSettings()),
                        cache_enabled=cache_on,
                    ),
                    PAID_PROVIDERS,
                )
            )
        return jsonify(version=version, settings=server_settings, providers=rows)

    def open_resources() -> tuple[FlightStore, RequestBudget]:
        """The store and an unlimited budget of one job; each job opens its own."""
        return search_setup.create_search_resources(
            cache_dir=cache_dir,
            cache_ttl=cache_ttl,
            cache_enabled=cache_enabled,
            request_limit=None,
        )

    def job_fallbacks(cache: FlightStore) -> Fallbacks | None:
        """The paid fallbacks of one job; each run and deep search its own."""
        return search_setup.build_fallbacks(providers, cache)

    @app.post("/api/estimate")
    def estimate_search():
        return search_submission(estimate=True)

    @app.post("/api/searches")
    def start_search():
        return search_submission(estimate=False)

    def search_submission(*, estimate: bool):
        if not same_origin():
            return jsonify(
                error="Searches must start from the local flight-search page."
            ), 403

        fields = request.get_json(silent=True)
        if not isinstance(fields, dict):
            return jsonify(error="Send a JSON object with search fields."), 400
        search_type = fields.pop("type", "roundtrip")
        if search_type not in ("oneway", "roundtrip"):
            return jsonify(error="Unknown search type."), 400
        try:
            today = date.today()
            query_defaults = current_defaults(today)
            if search_type == "oneway":
                query_defaults = replace(query_defaults, depart_days=())
            query = _parse_fields(
                fields,
                query_defaults,
                known_regions,
                search_type=search_type,
            )
            plan = (
                prepare_oneway(
                    _oneway_query(query),
                    today=today,
                    airport_loader=airport_loader,
                    airline_source="airlines",
                )
                if search_type == "oneway"
                else prepare_roundtrip(
                    query,
                    today=today,
                    airport_loader=airport_loader,
                    airline_source="airlines",
                )
            )
            cache, budget = open_resources()
            if estimate:
                try:
                    requests = (
                        oneway.uncached_requests(plan, cache)
                        if isinstance(plan, OnewayPlan)
                        else roundtrip.uncached_requests(plan, cache)
                    )
                finally:
                    cache.close()
                # The browser shows the warnings at the destination field
                # before the search (ADR 0016, decision 5).
                return jsonify(
                    requests=requests,
                    over_limit=requests > query.max_requests,
                    warnings=list(plan.warnings),
                )
            fallbacks = job_fallbacks(cache)
        except ValueError as exc:
            return jsonify(_input_error(exc)), 400
        except (AirportDataError, StoreError) as exc:
            return jsonify(error=str(exc)), 500

        search_id = uuid4().hex
        run = _SearchRun(
            plan,
            search_type,
            max(1, query.per_city),
            query.max_requests,
        )
        with runs_lock:
            runs[search_id] = run

        def execute() -> None:
            try:
                try:
                    ending = (
                        execute_oneway(plan)
                        if isinstance(plan, OnewayPlan)
                        else execute_roundtrip(plan)
                    )
                finally:
                    # However the run ends, its log names the paid requests.
                    log_fallback_summary(fallbacks, logger)
                    # A kept run holds no connection (ADR 0009), so the store
                    # closes before the run shows its end; a failing close
                    # keeps the end the run reached (docs/architecture.md,
                    # Browser search with polling).
                    _close_quietly(cache)
                run.finish(**ending)
            except SearchCancelled:
                run.finish(status="cancelled")
            except Exception as exc:
                logger.exception("Browser search failed")
                run.finish(status="error", error=str(exc) or type(exc).__name__)

        def execute_oneway(plan: OnewayPlan) -> dict[str, Any]:
            started = monotonic()
            logger.debug(
                "One-way plan: %s · %s to %s · %d departure days, %d destinations · "
                "%d batches + %d single airports · estimated requests: %d "
                "(warning threshold: %d) · cache: %s",
                ", ".join(plan.origins),
                plan.start,
                plan.end,
                len(plan.days),
                len(plan.destinations),
                len(plan.batches),
                len(plan.explicit),
                plan.estimated_requests,
                query.max_requests,
                "enabled" if cache.active else "disabled",
            )
            result = run_oneway(
                plan,
                cache=cache,
                budget=budget,
                fallbacks=fallbacks,
                progress=run,
                cancel=run.cancel,
            )
            warnings = _oneway_warnings(result)
            logger.debug(
                "One-way finished in %.0f ms · cities: %d · requests: %d · "
                "cache: %d hits, %d misses, %d writes · failures: %d",
                (monotonic() - started) * 1000,
                len(result.cities),
                budget.used,
                cache.stats.hits,
                cache.stats.misses,
                cache.stats.writes,
                len(result.failures),
            )
            return {
                "status": "done",
                "result": build_oneway_view(
                    result, plan=plan, per_city=run.per_city, stale=stale()
                ),
                "result_source": result,
                "warnings": warnings,
            }

        def execute_roundtrip(plan: RoundtripPlan) -> dict[str, Any]:
            started = monotonic()
            search_request = plan.request
            logger.debug(
                "Plan: %s · %s to %s · %d date pairs, %d destinations · "
                "%d per batch · estimated requests: %d (warning threshold: %d) · cache: %s",
                ", ".join(search_request.origins),
                plan.start,
                plan.end,
                len(search_request.pairs),
                len(search_request.destinations),
                search_request.batch_size,
                plan.estimated_requests,
                plan.max_requests,
                "enabled" if cache.active else "disabled",
            )
            result = search_runner(
                search_request,
                cache=cache,
                budget=budget,
                progress=run,
                cancel=run.cancel,
                fallbacks=fallbacks,
            )
            results, outbound = _result_payload(result, plan, stale())
            # The warnings of the plan went with the estimate (ADR 0016,
            # decision 5); the status keeps those of failed requests.
            failures = run.snapshot().get("discovery_failures", 0)
            warnings = (
                (f"{failures} discovery requests failed. Results may be incomplete.",)
                if failures
                else ()
            )
            logger.debug(
                "Finished in %.0f ms · confirmed pairs: %d · requests: %d · "
                "cache: %d hits, %d misses, %d writes · discovery failures: %d",
                (monotonic() - started) * 1000,
                len(results["pairs"]),
                budget.used,
                cache.stats.hits,
                cache.stats.misses,
                cache.stats.writes,
                failures,
            )
            return {
                "status": "done",
                "result": results,
                "outbound": outbound,
                "result_source": result if isinstance(result, SearchResult) else None,
                "warnings": warnings,
            }

        Thread(target=execute, name=f"search-{search_id[:8]}", daemon=True).start()
        return jsonify(id=search_id), 202

    @app.get("/api/searches/<search_id>")
    def search_state(search_id: str):
        with runs_lock:
            run = runs.get(search_id)
        if run is None:
            return jsonify(error="Search not found."), 404
        return jsonify(run.snapshot())

    @app.post("/api/searches/<search_id>/cancel")
    def cancel_search(search_id: str):
        if not same_origin():
            return jsonify(
                error="Cancel requests must come from the local flight-search page."
            ), 403
        with runs_lock:
            run = runs.get(search_id)
        if run is None:
            return jsonify(error="Search not found."), 404
        status = run.request_cancel()
        return jsonify(status=status), 202 if status == "cancelling" else 200

    def finished_run(search_id: str):
        """The finished run of a search, or the error answer for it."""
        with runs_lock:
            run = runs.get(search_id)
        if run is None:
            return None, (jsonify(error="Search not found."), 404)
        status = run.snapshot()["status"]
        if status == "running":
            return None, (jsonify(error="The search has not finished yet."), 409)
        if status == "cancelled":
            return None, (
                jsonify(
                    error="The search was cancelled, so there is nothing to search."
                ),
                409,
            )
        if status != "done" or run.result is None:
            return None, (
                jsonify(error="The search failed, so there is nothing to search."),
                409,
            )
        return run, None

    def comparison_target(run, fields):
        """Resolve the target described by query arguments or a JSON body."""
        kind = fields.get("kind")
        if not isinstance(kind, str) or kind not in (
            "pair",
            "combination",
            "oneway",
        ):
            return None, (jsonify(error="Unknown market comparison kind."), 400)
        for name in ("row", "outbound", "return"):
            value = fields.get(name)
            if value is not None and not isinstance(value, str):
                return None, (jsonify(error=f"{name} must be a string."), 400)
        settings = _plan_settings(run.plan)
        try:
            adults = _adults_field(fields.get("adults"), settings.adults)
        except ValueError as exc:
            return None, (jsonify(error=str(exc)), 400)
        try:
            target = market_compare.resolve_target(
                run.result,
                kind=kind,
                settings=settings,
                row=fields.get("row"),
                outbound=fields.get("outbound"),
                return_id=fields.get("return"),
                outbound_projection=run.outbound_projection,
                adults=adults,
            )
        except market_compare.UnknownTarget as exc:
            return None, (jsonify(error=str(exc)), 404)
        return target, None

    @app.get("/api/searches/<search_id>/market-comparison")
    def market_comparison_estimate(search_id: str):
        run, failure = finished_run(search_id)
        if failure:
            return failure
        target, failure = comparison_target(run, request.args)
        if failure:
            return failure
        settings = target.settings(_plan_settings(run.plan))
        markets = market_compare.load_markets()
        thorough = _flag(request.args.get("thorough"))
        plan = market_compare.plan_market_comparison(target, markets, thorough=thorough)
        vendor_requests = plan.vendor_requests
        return jsonify(
            target=target.summary(),
            currency=settings.currency,
            markets=len(markets),
            requests=plan.requests,
            over_limit=plan.requests > run.max_requests,
            vendor_requests=vendor_requests,
            vendor_requests_max=plan.vendor_requests_max,
            estimated_seconds=_estimated_seconds(vendor_requests),
            passes=plan.passes,
            thorough=thorough,
        )

    @app.post("/api/searches/<search_id>/market-comparison")
    def start_market_comparison(search_id: str):
        nonlocal comparison_owner
        if not same_origin():
            return jsonify(
                error="Market comparisons must start from the local flight-search page."
            ), 403
        run, failure = finished_run(search_id)
        if failure:
            return failure
        fields = request.get_json(silent=True)
        if not isinstance(fields, dict):
            return jsonify(error="Send a JSON object with comparison fields."), 400
        target, failure = comparison_target(run, fields)
        if failure:
            return failure
        settings = target.settings(_plan_settings(run.plan))
        markets = market_compare.load_markets()
        thorough = _flag(fields.get("thorough"))
        plan = market_compare.plan_market_comparison(target, markets, thorough=thorough)
        vendor_requests = plan.vendor_requests
        estimated_seconds = _estimated_seconds(vendor_requests)
        with comparison_lock:
            if comparison_owner is not None:
                return jsonify(error="A market comparison is already running."), 409
            comparison_owner = search_id

        def release_slot() -> None:
            nonlocal comparison_owner
            with comparison_lock:
                if comparison_owner == search_id:
                    comparison_owner = None

        # The comparison's own store for its history, opened before 202 like
        # every job's (ADR 0017); an unusable cache refuses the start.
        try:
            history, _ = open_resources()
        except StoreError as exc:
            release_slot()
            return jsonify(error=str(exc)), 500
        cancel = run.begin_comparison(
            target.summary(),
            len(markets),
            plan.requests,
            vendor_requests,
            estimated_seconds,
            passes=plan.passes,
            currency=settings.currency,
        )
        if cancel is None:
            _close_quietly(history)
            release_slot()
            return jsonify(error="A market comparison is already running."), 409
        attempt_id = uuid4()
        started_at = datetime.now(UTC)

        def save_history(
            results: Sequence[market_compare.MarketResult],
            status: str,
            finished_at: datetime,
            errors: dict[str, str | None],
        ) -> bool:
            """Append the comparison once; False when that failed (logged)."""
            if not results:
                return True
            try:
                history.put_market_comparison(
                    market_compare.history_record(
                        target,
                        results,
                        settings,
                        attempt_id=attempt_id,
                        status=status,
                        thorough=thorough,
                        started_at=started_at,
                        finished_at=finished_at,
                        planned_markets=len(markets),
                        errors=errors,
                    )
                )
            except Exception:
                logger.exception("Market comparison not saved to history")
                return False
            return True

        def execute() -> None:
            try:

                def progress(result: market_compare.MarketResult) -> None:
                    run.comparison_update(
                        market_compare.market_payload(result, target, settings)
                    )

                status = "done"
                error = None
                vendor_error = None
                shopping_error = None
                results: list[market_compare.MarketResult] = []
                job: market_compare.MarketComparisonJob | None = None
                try:
                    concurrency = _plan_concurrency(run.plan)
                    job = market_compare.MarketComparisonJob(
                        plan,
                        settings,
                        workers=concurrency,
                        browser_concurrency=concurrency,
                        thorough=thorough,
                    )
                    results = job.run(
                        cancel=cancel,
                        progress=progress,
                        on_phase=run.comparison_phase,
                    )
                    if run.settle_comparison():
                        status = "cancelled"
                    elif results and all(
                        result.status == "failed" for result in results
                    ):
                        status = "error"
                        error = "No market could be compared."
                except Exception as exc:
                    logger.exception("Market comparison failed")
                    run.settle_comparison()
                    status = "error"
                    error = str(exc) or type(exc).__name__
                    # The job owns its results: what it accepted before the
                    # error, a confirmed outbound of an unfinished market too.
                    results = list(job.observed_results()) if job else []
                finally:
                    if job is not None:
                        vendor_error = job.vendor_error
                        shopping_error = job.shopping_error
                finished_at = datetime.now(UTC)

                try:
                    live = run.snapshot().get("comparison") or {}
                    payload: dict[str, Any] = market_compare.comparison_payload(
                        target,
                        results,
                        settings,
                        status=status,
                        winner=market_compare.winner_code(results),
                        error=error,
                        search=live.get("search"),
                        vendors=live.get("vendors"),
                        vendor_requests=vendor_requests,
                        estimated_seconds=estimated_seconds,
                        passes=plan.passes,
                        vendor_error=vendor_error,
                        shopping_error=shopping_error,
                    )
                except Exception as exc:
                    logger.exception("Market comparison finalisation failed")
                    # Browser and history both end as error.
                    status = "error"
                    error = str(exc) or type(exc).__name__
                    payload = {
                        "status": "error",
                        "phase": "done",
                        "error": error,
                        "winner": None,
                        "current": settings.country,
                        "checked_at": datetime.now(UTC).isoformat(),
                    }

                if history.active:
                    saved = save_history(
                        results,
                        status,
                        finished_at,
                        {
                            "error": error,
                            "shopping_error": shopping_error,
                            "vendor_error": vendor_error,
                        },
                    )
                    payload["history_save_failed"] = not saved
                # A finished job holds no connection (ADR 0009), so the store
                # closes before the comparison shows its end. A failing close
                # is only logged: the browser keeps the status of the stored
                # head.
                _close_quietly(history)
                run.comparison_finish(payload)
            finally:
                # Closed already unless the job broke off before its end.
                _close_quietly(history)
                release_slot()

        try:
            Thread(
                target=execute,
                name=f"market-compare-{search_id[:8]}",
                daemon=True,
            ).start()
        except Exception as exc:
            logger.exception("Market comparison could not start")
            _close_quietly(history)
            run.settle_comparison()
            run.comparison_finish(
                {
                    "status": "error",
                    "phase": "done",
                    "error": str(exc) or type(exc).__name__,
                    "winner": None,
                    "current": settings.country,
                }
            )
            release_slot()
            return jsonify(error="The market comparison could not start."), 500
        return jsonify(
            status="running",
            target=target.summary(),
            currency=settings.currency,
            phase="searching",
            total=len(markets),
            requests=plan.requests,
            vendor_requests=vendor_requests,
            estimated_seconds=estimated_seconds,
            passes=plan.passes,
            thorough=thorough,
            started_at=run.snapshot().get("comparison", {}).get("started_at"),
        ), 202

    @app.post("/api/searches/<search_id>/market-comparison/cancel")
    def cancel_market_comparison(search_id: str):
        if not same_origin():
            return jsonify(
                error="Cancel requests must come from the local flight-search page."
            ), 403
        with runs_lock:
            run = runs.get(search_id)
        if run is None:
            return jsonify(error="Search not found."), 404
        if not run.cancel_comparison():
            return jsonify(error="No market comparison is running."), 409
        return jsonify(status="cancelling"), 202

    @app.get("/api/searches/<search_id>/cities/<path:city_key>/deep-search")
    def deep_search_estimate(search_id: str, city_key: str):
        run, failure = finished_run(search_id)
        if failure:
            return failure
        kind = request.args.get("kind")
        if kind not in (None, "pair"):
            return jsonify(error=f"Unknown deep search: {kind}."), 400
        try:
            choices = deep_search_choices(
                run.result,
                run.plan,
                city_key,
                depart=request.args.get("depart"),
                ret=request.args.get("ret"),
                pair=kind == "pair",
            )
        except UnknownCity:
            return jsonify(error="City not found."), 404
        except DeepSearchError as exc:
            return jsonify(error=str(exc)), 400
        return jsonify(choices=choices)

    @app.post("/api/searches/<search_id>/cities/<path:city_key>/deep-search")
    def start_deep_search(search_id: str, city_key: str):
        if not same_origin():
            return jsonify(
                error="Deep searches must start from the local flight-search page."
            ), 403
        run, failure = finished_run(search_id)
        if failure:
            return failure
        fields = request.get_json(silent=True)
        if not isinstance(fields, dict) or not isinstance(fields.get("kind"), str):
            return jsonify(error="Send a JSON object with the kind of search."), 400
        try:
            job = plan_deep_search(
                run.result,
                run.plan,
                city_key,
                fields["kind"],
                depart=fields.get("depart"),
                ret=fields.get("ret"),
            )
        except UnknownCity:
            return jsonify(error="City not found."), 404
        except DeepSearchError as exc:
            return jsonify(error=str(exc)), 400
        try:
            # Its own store: the run's store closed when the run ended.
            cache, budget = open_resources()
        except StoreError as exc:
            return jsonify(error=str(exc)), 500
        cancel = run.begin_action(city_key, job.requests)
        if cancel is None:
            cache.close()
            return jsonify(error="A deep search of this city is running."), 409
        fallbacks = job_fallbacks(cache)

        def execute() -> None:
            done = 0
            error = None

            def progress(count: int) -> None:
                nonlocal done
                done = count
                run.action_progress(city_key, count)

            try:
                try:
                    fetched = job.run(
                        run.result,
                        cache=cache,
                        budget=budget,
                        fallbacks=fallbacks,
                        cancel=cancel,
                        progress=progress,
                    )
                except FetchFailed as exc:
                    # Like a cancel, a failed fetch keeps what came before it.
                    logger.exception("Deep search failed")
                    fetched = exc.options
                    cause = exc.__cause__
                    error = str(cause) or type(cause).__name__
                finally:
                    # A finished job holds no connection (ADR 0009), so the
                    # store closes before the deep search shows its end.
                    try:
                        cache.close()
                    except Exception as exc:
                        # What it fetched is kept (ADR 0009) and an earlier
                        # error stays the answer.
                        logger.exception("Closing the cache failed")
                        if error is None:
                            error = str(exc) or type(exc).__name__
                with run.loading:
                    merged = job.merge(run.result, fetched)
                    warnings = None
                    if isinstance(run.plan, OnewayPlan):
                        # a one-way plan plans a one-way deep search
                        assert isinstance(merged, OnewayResult)
                        payload = build_oneway_view(
                            merged, plan=run.plan, per_city=run.per_city, stale=stale()
                        )
                        outbound = None
                        warnings = _oneway_warnings(merged)
                    else:
                        payload, outbound = _result_payload(merged, run.plan, stale())
                    logger.debug(
                        "Deep search %s for %s loaded · requests: %d",
                        fields["kind"],
                        _city_name(payload, city_key),
                        budget.used,
                    )
                    log_fallback_summary(fallbacks, logger)
                    if error is not None:
                        status = "error"
                    elif cancel.is_set() and done < job.requests:
                        status = "cancelled"
                    else:
                        status = "done"
                    run.end_action(
                        city_key,
                        status,
                        merged,
                        payload,
                        outbound,
                        error=error,
                        warnings=warnings,
                    )
            except Exception as exc:
                log_fallback_summary(fallbacks, logger)
                logger.exception("Deep search failed")
                run.end_action(city_key, "error", error=str(exc) or type(exc).__name__)

        Thread(target=execute, name=f"deep-search-{search_id[:8]}", daemon=True).start()
        return jsonify(status="running", total=job.requests), 202

    @app.post("/api/searches/<search_id>/cities/<path:city_key>/deep-search/cancel")
    def cancel_deep_search(search_id: str, city_key: str):
        if not same_origin():
            return jsonify(
                error="Cancel requests must come from the local flight-search page."
            ), 403
        with runs_lock:
            run = runs.get(search_id)
        if run is None:
            return jsonify(error="Search not found."), 404
        if not run.cancel_action(city_key):
            return jsonify(error="No deep search of this city is running."), 409
        return jsonify(status="cancelling"), 202

    @app.get("/api/searches/<search_id>/booking")
    def booking(search_id: str):
        with runs_lock:
            run = runs.get(search_id)
        outbound_id = request.args.get("outbound", "")
        return_id = request.args.get("return", "")
        try:
            url = run.booking_url(outbound_id, return_id) if run else None
        except Exception:
            logger.exception("Could not create combined booking link")
            return jsonify(error="The booking link could not be generated."), 500
        if url is None:
            return jsonify(error="This flight combination was not found."), 404
        return redirect(url)

    return app
