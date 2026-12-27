"""Text and JSON rendering of search results."""

from __future__ import annotations

import json
from collections.abc import Iterable
from datetime import datetime
from typing import Any

from rich.cells import cell_len
from rich.console import Console
from rich.markup import escape
from rich.style import Style
from rich.table import Table
from rich.text import Text

from flight_search.combine import (
    FlightOption,
    Itinerary,
    StaleCheck,
    direction_dict,
    never_stale,
)
from flight_search.config import SearchSettings
from flight_search.links import leg_url
from flight_search.oneway import OnewayCity, OnewayFlight

_WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
_AMBER = "#aa6d19"
_COLUMN_GAP = "  "
_LABEL_WIDTH = 3

FlightColumns = tuple[Text, Text, Text, Text]

# Ends the head line of a result whose price is older than stale_after.
STALE_MARK = " · stale price"

SYMBOLS = {"EUR": "€", "USD": "$", "GBP": "£", "CHF": "CHF ", "JPY": "¥"}


def fmt_money(price: float, currency: str) -> str:
    symbol = SYMBOLS.get(currency.upper())
    if price == int(price):
        amount = f"{int(price):,}"
    else:
        amount = f"{price:,.2f}"
    return f"{symbol}{amount}" if symbol else f"{amount} {currency}"


def _layover_time(minutes: int) -> str:
    hours, mins = divmod(minutes, 60)
    return f"[{hours}:{mins:02d} h]"


def _days_between(earlier: str, later: str) -> int:
    return (
        datetime.fromisoformat(later).date() - datetime.fromisoformat(earlier).date()
    ).days


def _arrival_day_marker(departure: str, arrival: str, *, signed: bool) -> str:
    days = _days_between(departure, arrival)
    return f" {days:+d}" if days > 0 or (signed and days < 0) else ""


def _route(option: FlightOption) -> str:
    """Show flight legs and mark any ground transfer between airports."""
    if not option.legs:
        return "→"
    route = [option.origin]
    for leg in option.legs:
        if route[-1] != leg.origin:
            route.extend((" ⇢ ", leg.origin))
        route.extend(("→", leg.destination))
    return "".join(route)


def _flight_date(departure: datetime) -> str:
    return f"{_WEEKDAYS[departure.weekday()]} {departure:%d.%m.}"


def _flight_columns(
    label: str | None, departure: str, arrival: str, route: Text, airline: str
) -> FlightColumns:
    """The columns of one flight row; a ``label`` of None leaves out its column."""
    depart_at = datetime.fromisoformat(departure)
    arrive_at = datetime.fromisoformat(arrival)
    prefix = "" if label is None else f"{label:{_LABEL_WIDTH}}{_COLUMN_GAP}"
    when = Text(f"{prefix}{_flight_date(depart_at)}", style="dim")
    # Only one-way rows omit the direction label and show previous-day arrivals.
    marker = _arrival_day_marker(departure, arrival, signed=label is None)
    times = Text(f"{depart_at:%H:%M} – {arrive_at:%H:%M}{marker}")
    return when, route, times, Text.assemble((airline, _AMBER))


def _direction_columns(label: str | None, option: FlightOption) -> FlightColumns:
    route = Text(option.origin)
    layovers = option.layovers
    for index, leg in enumerate(option.legs):
        if index:
            airport, minutes = layovers[index - 1]
            route.append(f" {_layover_time(minutes)}", style="dim")
            if airport != leg.origin:
                route.append(f" ⇢ {leg.origin}")
        route.append(f" → {leg.destination}")

    airlines = [leg.airline for leg in option.legs]
    codes = airlines[0] if len(set(airlines)) == 1 else "/".join(airlines)
    columns = _flight_columns(label, option.departure, option.arrival, route, codes)
    if option.self_transfer:
        columns[-1].append(f"{_COLUMN_GAP}self-transfer", style="dim")
    return columns


def _flight_line(
    columns: tuple[Text, ...], widths: tuple[int, ...], indent: int, width: int
) -> Text:
    required = indent + len(_COLUMN_GAP) * (len(columns) - 1)
    required += sum(
        max(column.cell_len, preferred)
        for column, preferred in zip(columns, widths, strict=True)
    )
    line = Text(" " * indent)
    for index, column in enumerate(columns):
        if index:
            line.append(_COLUMN_GAP)
        line.append(column)
        if required <= width:
            line.append(" " * max(0, widths[index] - column.cell_len))
    return line


def _detail_rows(label: str | None, option: FlightOption) -> list[FlightColumns | Text]:
    """One row per leg, with connection notes between legs.

    A ``label`` of None leaves out the label column.
    """
    layovers = option.layovers
    rows: list[FlightColumns | Text] = []
    continuation = "" if label is None else " " * (_LABEL_WIDTH + len(_COLUMN_GAP))
    for index, leg in enumerate(option.legs):
        columns = _flight_columns(
            "" if index and label is not None else label,
            leg.departure,
            leg.arrival,
            Text(f"{leg.origin} → {leg.destination}"),
            f"{leg.airline} {leg.flight_number}",
        )
        if leg.operating_airline != leg.airline:
            columns[-1].append("  operated by ", style="dim")
            columns[-1].append(leg.operating_airline, style=_AMBER)
        rows.append(columns)
        if index < len(layovers):
            airport, minutes = layovers[index]
            following = option.legs[index + 1]
            airport_change = airport != following.origin
            connection = (
                f"{airport} ⇢ {following.origin}" if airport_change else airport
            )
            note = f"{continuation}connection {connection} {_layover_time(minutes)}"
            if airport_change:
                note += " · airport change"
            if _days_between(leg.arrival, following.departure) > 0:
                note += " · overnight"
            rows.append(Text(note, style="dim"))
    if option.self_transfer:
        rows.append(
            Text(
                f"{continuation}self-transfer: separate tickets, connections at your own risk",
                style="dim",
            )
        )
    return rows


def _detail_links(itinerary: Itinerary, console: Console, indent: int) -> None:
    _link_line(
        [
            ("trip", itinerary.booking_url),
            ("outbound", itinerary.outbound_url),
            ("return", itinerary.return_url),
        ],
        console,
        indent,
    )


def _link_line(
    labelled: list[tuple[str, str | None]], console: Console, indent: int
) -> None:
    """One line of labelled Google Flights links, raw URLs without OSC-8."""
    links = [(label, url) for label, url in labelled if url]
    if not links:
        return
    if console.is_terminal:
        line = Text(" " * indent)
        line.append("Google Flights", style="dim")
        for label, url in links:
            line.append(" · ", style="dim")
            line.append(label, style=Style(color="cyan", link=url))
        console.print(line)
    else:
        for label, url in links:
            console.print(
                Text.assemble((" " * indent + f"{label} link: ", "dim"), url),
                soft_wrap=True,
            )


def link_cell(url: str | None) -> str:
    """Rich markup for a clickable Google Flights link."""
    if not url:
        return "—"
    return f"[link={url}][cyan]open[/cyan][/link]"


def render_links(
    urls: list[str | None],
    *,
    console: Console,
    title: str = "Google Flights links:",
) -> None:
    """Print the raw URL of each numbered row when the terminal cannot render
    OSC-8 hyperlinks."""
    if console.is_terminal:
        return
    rows = [(i, url) for i, url in enumerate(urls, 1) if url]
    if not rows:
        return
    console.print()
    console.print(f"[dim]{title}[/dim]")
    for index, url in rows:
        console.print(f"{index}. {url}", soft_wrap=True)


def format_window_line(depart_label: str, return_label: str) -> str:
    parts = []
    if depart_label != "any time":
        parts.append(f"depart {depart_label}")
    if return_label != "any time":
        parts.append(f"return {return_label}")
    if not parts:
        return "Any departure / arrival time"
    return " · ".join(parts) + " (local times)"


def render_results(
    itineraries: list[Itinerary],
    *,
    console: Console,
    query_lines: list[str],
    stale: StaleCheck = never_stale,
    show_roundtrip: bool = False,
    verbose: bool = False,
) -> None:
    console.print()
    for line in query_lines:
        console.print(Text(line, style="dim"))
    console.print()

    if not itineraries:
        console.print(Text("No itineraries matched.", style="bold red"))
        return

    rank_width = len(str(len(itineraries)))
    prices = [fmt_money(it.total, it.out.currency) for it in itineraries]
    price_width = max(map(cell_len, prices))
    place_width = max(cell_len(f"{it.city} ({it.country})") for it in itineraries)
    indent = rank_width + price_width + 2 * len(_COLUMN_GAP)
    result_rows = [
        [*_detail_rows("out", it.out), *_detail_rows("in", it.ret)]
        if verbose
        else [_direction_columns("out", it.out), _direction_columns("in", it.ret)]
        for it in itineraries
    ]
    available = console.width - indent - 3 * len(_COLUMN_GAP)
    fitting = [
        columns
        for rows in result_rows
        for columns in rows
        if isinstance(columns, tuple)
        and sum(column.cell_len for column in columns) <= available
    ]
    widths = (
        tuple(max(column.cell_len for column in group) for group in zip(*fitting))
        if fitting
        else (0, 0, 0, 0)
    )
    # The final column has no trailing padding.
    widths = (*widths[:-1], 0)

    for rank, (itinerary, price, rows) in enumerate(
        zip(itineraries, prices, result_rows, strict=True), 1
    ):
        if rank > 1:
            console.print()
        segments = len(itinerary.out.legs) + len(itinerary.ret.legs)
        nights = "night" if itinerary.nights == 1 else "nights"
        segment_label = "segment" if segments == 1 else "segments"
        head = Text.assemble(
            (f"{rank:>{rank_width}}", "dim"),
            _COLUMN_GAP + " " * (price_width - cell_len(price)),
            (price, "bold green"),
            _COLUMN_GAP,
        )
        head.append(itinerary.city, style="cyan")
        country = f" ({itinerary.country})"
        padding = place_width - cell_len(itinerary.city + country)
        head.append(
            f"{country}{' ' * padding} · {itinerary.nights} {nights}"
            f" · {segments} {segment_label}",
            style="dim",
        )
        if itinerary.open_jaw_label:
            head.append(f" · Open jaw: {itinerary.open_jaw_label}", style="dim")
        if show_roundtrip:
            delta = itinerary.roundtrip_delta
            comparison = "n/a"
            if delta is not None:
                sign = "+" if delta >= 0 else "−"
                comparison = f"{sign}{fmt_money(abs(delta), itinerary.out.currency)}"
            head.append(f" · vs RT {comparison}", style="dim")
        if stale(itinerary.fetched_at):
            head.append(STALE_MARK, style=_AMBER)
        if not verbose and console.is_terminal and itinerary.booking_url:
            head.append(" · ", style="dim")
            head.append("open", style=Style(color="cyan", link=itinerary.booking_url))

        console.print(head)
        for row in rows:
            if isinstance(row, Text):
                console.print(Text(" " * indent).append(row))
            else:
                console.print(_flight_line(row, widths, indent, console.width))
        if verbose:
            if itinerary.roundtrip_price is not None:
                price = fmt_money(itinerary.roundtrip_price, itinerary.out.currency)
                console.print(
                    Text(f"{' ' * indent}conventional round-trip: {price}", style="dim")
                )
            _detail_links(itinerary, console, indent)

    if not verbose:
        render_links([it.booking_url for it in itineraries], console=console)


def render_best_per_city(itineraries: Iterable[Itinerary], *, console: Console) -> None:
    best: dict[str, Itinerary] = {}
    for itinerary in itineraries:
        current = best.get(itinerary.city_key)
        if current is None or itinerary.total < current.total:
            best[itinerary.city_key] = itinerary
    if not best:
        return

    rows = sorted(best.values(), key=lambda item: item.total)
    table = Table(title="Best per city", box=None, pad_edge=False, show_edge=False)
    table.add_column("Total", justify="right", style="bold green")
    table.add_column("City", style="cyan")
    table.add_column("Dates")
    table.add_column("Route")
    table.add_column("Nights", justify="right")
    table.add_column("Link", justify="center")

    for itinerary in rows:
        table.add_row(
            fmt_money(itinerary.total, itinerary.out.currency),
            f"{itinerary.city} ({itinerary.country})",
            f"{itinerary.depart_date} → {itinerary.return_date}",
            f"{_route(itinerary.out)} / {_route(itinerary.ret)}",
            str(itinerary.nights),
            link_cell(itinerary.booking_url),
        )
    console.print()
    console.print(table)
    render_links(
        [it.booking_url for it in rows], console=console, title="Best per city links:"
    )


def results_payload(
    itineraries: list[Itinerary],
    *,
    query: dict[str, Any],
    stats: dict[str, Any],
    failed: list[str],
    windows: dict[str, str],
) -> dict[str, Any]:
    best: dict[str, Itinerary] = {}
    for itinerary in itineraries:
        current = best.get(itinerary.city_key)
        if current is None or itinerary.total < current.total:
            best[itinerary.city_key] = itinerary

    return {
        "query": query,
        "windows": windows,
        "stats": stats,
        "count": len(itineraries),
        "results": [itinerary.to_dict() for itinerary in itineraries],
        "best_per_city": [
            itinerary.to_dict()
            for itinerary in sorted(best.values(), key=lambda item: item.total)
        ],
        "failed": failed,
    }


def dump_json(payload: dict[str, Any], console: Console) -> None:
    console.print_json(json.dumps(payload, ensure_ascii=False))


# --verbose lists at most this many flights per city, the cheapest first; the
# JSON keeps all. The number is an implementation choice.
ONEWAY_VERBOSE_FLIGHTS = 5


def _plural(count: int, word: str) -> str:
    return f"{count} {word}" if count == 1 else f"{count} {word}s"


def render_oneway(
    cities: list[OnewayCity],
    *,
    settings: SearchSettings,
    console: Console,
    query_lines: list[str],
    stale: StaleCheck = never_stale,
    verbose: bool = False,
) -> None:
    """One block per city: its cheapest flight, with ``verbose`` the next ones too."""
    console.print()
    for line in query_lines:
        console.print(Text(line, style="dim"))
    console.print()

    shown = [
        city.flights[:ONEWAY_VERBOSE_FLIGHTS] if verbose else city.flights[:1]
        for city in cities
    ]
    rank_width = len(str(len(cities)))
    prices = [fmt_money(c.best.option.price, c.best.option.currency) for c in cities]
    price_width = max(map(cell_len, prices))
    places = [f"{city.city.display} ({city.city.country})" for city in cities]
    place_width = max(map(cell_len, places))
    indent = rank_width + price_width + 2 * len(_COLUMN_GAP)
    city_rows = [
        [
            _detail_rows(None, flight.option)
            if verbose
            else [_direction_columns(None, flight.option)]
            for flight in flights
        ]
        for flights in shown
    ]
    available = console.width - indent - 3 * len(_COLUMN_GAP)
    fitting = [
        columns
        for flights in city_rows
        for rows in flights
        for columns in rows
        if isinstance(columns, tuple)
        and sum(column.cell_len for column in columns) <= available
    ]
    widths = (
        tuple(max(column.cell_len for column in group) for group in zip(*fitting))
        if fitting
        else (0, 0, 0, 0)
    )
    # The final column has no trailing padding.
    widths = (*widths[:-1], 0)
    urls = [[leg_url(f.option, settings) for f in flights] for flights in shown]

    for rank, (city, price, place, flights, rows_per_flight, flight_urls) in enumerate(
        zip(cities, prices, places, shown, city_rows, urls, strict=True), 1
    ):
        if rank > 1:
            console.print()
        best = city.best.option
        head = Text.assemble(
            (f"{rank:>{rank_width}}", "dim"),
            _COLUMN_GAP + " " * (price_width - cell_len(price)),
            (price, "bold green"),
            _COLUMN_GAP,
        )
        head.append(city.city.display, style="cyan")
        head.append(
            f" ({city.city.country}){' ' * (place_width - cell_len(place))}"
            f" · {_plural(len(best.legs), 'segment')}",
            style="dim",
        )
        if verbose and len(city.flights) > 1:
            head.append(f" · {_plural(len(city.flights), 'flight')}", style="dim")
        if stale(best.fetched_at):
            head.append(STALE_MARK, style=_AMBER)
        if not verbose and console.is_terminal:
            head.append(" · ", style="dim")
            head.append("open", style=Style(color="cyan", link=flight_urls[0]))
        console.print(head)

        for index, (flight, rows, url) in enumerate(
            zip(flights, rows_per_flight, flight_urls, strict=True)
        ):
            if index:
                option = flight.option
                line = Text(
                    f"{' ' * indent}{fmt_money(option.price, option.currency)}"
                    f" · {_plural(len(option.legs), 'segment')}",
                    style="dim",
                )
                if stale(option.fetched_at):
                    line.append(STALE_MARK, style=_AMBER)
                console.print(line)
            for row in rows:
                if isinstance(row, Text):
                    console.print(Text(" " * indent).append(row))
                else:
                    console.print(_flight_line(row, widths, indent, console.width))
            if verbose:
                _link_line([("flight", url)], console, indent)
        hidden = len(city.flights) - len(flights)
        if verbose and hidden:
            console.print(
                Text(
                    f"{' ' * indent}… and {_plural(hidden, 'more flight')}", style="dim"
                )
            )

    if not verbose:
        render_links([flight_urls[0] for flight_urls in urls], console=console)


def _oneway_hit(
    city: OnewayCity, flight: OnewayFlight, settings: SearchSettings
) -> dict[str, Any]:
    option = flight.option
    return {
        "city": city.city.display,
        "country": city.city.country,
        "city_codes": list(city.city.codes),
        "depart_date": flight.day.isoformat(),
        "total": round(option.price, 2),
        "currency": option.currency,
        "outbound": direction_dict(option),
        "booking_url": leg_url(option, settings),
    }


def oneway_payload(
    cities: list[OnewayCity],
    *,
    settings: SearchSettings,
    query: dict[str, Any],
    stats: dict[str, Any],
    failed: list[str],
    windows: dict[str, str],
) -> dict[str, Any]:
    """The envelope of ``results_payload`` with one-way hits.

    ``results`` holds every flight of the shown cities, city by city in core
    rank order; ``best_per_city`` the cheapest of each city by price.
    """
    results = [
        _oneway_hit(city, flight, settings)
        for city in cities
        for flight in city.flights
    ]
    best = sorted(
        (_oneway_hit(city, city.best, settings) for city in cities),
        key=lambda hit: hit["total"],
    )
    return {
        "query": query,
        "windows": windows,
        "stats": stats,
        "count": len(results),
        "results": results,
        "best_per_city": best,
        "failed": failed,
    }


# --- Market comparison -------------------------------------------------------

# The sections of ``comparison_payload`` a user can act on; the others say only
# that booking there does not help.
_DETAILED_SECTIONS = ("cheaper", "own")


def market_comparison_payload(comparison: dict[str, Any]) -> dict[str, Any]:
    """The JSON of a comparison: tickets only for the cheaper markets and the own one."""
    if "markets" not in comparison:
        return comparison
    short = ("code", "name", "status", "section", "checked", "best_total")
    return {
        **comparison,
        "markets": [
            market
            if market["section"] in _DETAILED_SECTIONS
            else {name: market[name] for name in short}
            for market in comparison["markets"]
        ],
    }


def _ticket_price(ticket: dict[str, Any]) -> str:
    """The vendors' price, else the marked price of the search (ADR 0015)."""
    confirmed = ticket["confirmed"]
    if confirmed and confirmed["offers"]:
        price = fmt_money(confirmed["price"], confirmed["currency"])
        return " · ".join([price, *(offer["vendor"] for offer in confirmed["offers"])])
    # The search prices single flights only, never the round-trip ticket.
    if "price" not in ticket:
        return "No price found" if confirmed else "Not checked"
    if ticket["status"] != "priced":
        return "No price found"
    return f"{fmt_money(ticket['price'], ticket['currency'])} · No vendor price"


def _market_lines(
    market: dict[str, Any], own: dict[str, Any] | None, currency: str
) -> list[str]:
    head = f"{market['name']} · {fmt_money(market['best_total'], currency)}"
    if own is not None and own is not market:
        saving = fmt_money(round(own["best_total"] - market["best_total"], 2), currency)
        certain = market["checked"] and own["checked"]
        head += (
            f" · {'' if certain else 'Potentially '}{saving} less than {own['name']}"
        )
    lines = [head]
    for name, ticket in (
        ("Outbound" if market["return"] else "Flight", market["outbound"]),
        ("Return", market["return"]),
        ("Round trip", market["roundtrip"]),
    ):
        if ticket:
            lines += [
                f"  {name} · {_ticket_price(ticket)}",
                f"  {ticket['booking_url']}",
            ]
    return lines


def _trip_line(leg: dict[str, Any]) -> str:
    departure = leg["flights"][0]["departure"]
    arrival = leg["flights"][-1]["arrival"]
    start, end = map(datetime.fromisoformat, (departure, arrival))
    marker = _arrival_day_marker(departure, arrival, signed=True)
    return f"{leg['route']} · {start:%a %d %b %Y} · {start:%H:%M} – {end:%H:%M}{marker}"


def _comparison_gaps(comparison: dict[str, Any], own_name: str) -> list[str]:
    """What the comparison could not do, so that it does not read as complete."""
    gaps = []
    if comparison["status"] == "cancelled":
        gaps.append("Cancelled. The comparison is incomplete.")
    if comparison["stopped"]:
        gaps.append(
            f"Flight missing in {own_name}. The other markets were not checked; "
            "use --all-markets to check them."
        )
    if comparison["vendor_error"]:
        gaps.append(f"Vendor prices incomplete: {comparison['vendor_error']}.")
    if comparison["shopping_error"]:
        gaps.append(
            f"Market check incomplete: {comparison['shopping_error']}. "
            "The other markets were not checked."
        )
    if comparison.get("history_save_failed"):
        gaps.append("Not saved to history.")
    return gaps


def render_market_comparison(comparison: dict[str, Any], console: Console) -> None:
    """Print what helps to book, in the order and sections of the comparison."""
    # A comparison that broke while its result was built has only its error.
    if "markets" not in comparison:
        return
    markets, currency = comparison["markets"], comparison["currency"]
    target = comparison["target"]
    lines = [_trip_line(leg) for leg in (target["outbound"], target["return"]) if leg]
    if stored_at := comparison.get("stored_at"):
        ended = datetime.fromisoformat(stored_at).astimezone()
        adults = target["adults"]
        lines.append(
            f"From {ended:%a %d %b %Y, %H:%M} · {len(markets)} markets · "
            f"{adults} {'adult' if adults == 1 else 'adults'}"
        )

    sections = {
        name: [market for market in markets if market["section"] == name]
        for name in ("own", "cheaper", "same", "more", "unchecked")
    }
    own_name = next((m["name"] for m in sections["own"]), comparison["current"])
    own = next((m for m in sections["own"] if m["best_total"] is not None), None)
    cheaper = sections["cheaper"]
    if comparison["status"] == "done" and not comparison["stopped"]:
        # Markets that were not asked could still have a price or a lower one.
        all_asked = not comparison["shopping_error"]
        if own is None and cheaper:
            lines.append(f"No price for {own_name}. Savings are unavailable.")
        elif own is None and all_asked:
            lines.append("No market has a price for these flights.")
        elif not cheaper and all_asked:
            lines.append("No cheaper market found")
    lines += _comparison_gaps(comparison, own_name)
    for market in [*cheaper, *([own] if own is not None else [])]:
        lines += _market_lines(market, own, currency)
    counts = [
        f"{len(sections[name])} {text}"
        for name, text in (
            ("same", "at the same price"),
            ("more", "costs more" if len(sections["more"]) == 1 else "cost more"),
            ("unchecked", "not fully checked"),
        )
        if sections[name]
    ]
    if counts:
        lines.append(" · ".join(counts))
    for line in lines:
        # A wrapped link could not be opened.
        console.print(escape(line), soft_wrap=True)
