"""The optional config file: option defaults, the home coordinate and own regions.

``$XDG_CONFIG_HOME/flight-search/config.toml`` (else ``~/.config/...``). Its
top-level keys are the destination names of the subcommand options; a value
becomes the option's default, so a flag on the command line still wins. Its
``[regions.<name>]`` tables join the built-in region ``europe`` (ADR 0016).
The tables ``[serpapi]`` and ``[searchapi]`` hold a paid provider's key and
the defaults of its options: ``--<provider>-<name>`` belongs to
``[<provider>] <name>`` (ADR 0007).
"""

from __future__ import annotations

import argparse
import math
import os
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from flight_search.config import BUILT_IN_REGIONS, Coordinate, Region


class ConfigError(ValueError):
    """The config file cannot be used; the message names the file."""


PaidProvider = Literal["serpapi", "searchapi"]
PAID_PROVIDERS: tuple[PaidProvider, ...] = ("serpapi", "searchapi")


@dataclass(frozen=True, slots=True)
class ProviderSettings:
    """A paid provider's table; ``api_key`` has no option."""

    api_key: str | None = field(default=None, repr=False)
    max_requests: int = 10
    fallback: bool = True


@dataclass(frozen=True, slots=True)
class Settings:
    path: Path | None = None
    options: Mapping[str, object] = field(default_factory=dict)
    home: Coordinate | None = None
    # The known regions: the built-in ones, then the file's in file order.
    regions: Mapping[str, Region] = field(
        default_factory=lambda: dict(BUILT_IN_REGIONS)
    )
    providers: Mapping[str, ProviderSettings] = field(
        default_factory=lambda: {name: ProviderSettings() for name in PAID_PROVIDERS}
    )


def config_path() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME")
    root = Path(base) if base else Path.home() / ".config"
    return root / "flight-search" / "config.toml"


def load(path: Path | None = None) -> Settings:
    """The settings of the file; empty settings when there is no file."""
    path = path or config_path()
    if not path.is_file():
        return Settings()
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        raise ConfigError(f"{path}: {exc}") from exc
    home = _home(data.pop("home", None), path)
    regions = _regions(data.pop("regions", {}), path)
    if home is None:
        for name, region in regions.items():
            if region.within_km is not None:
                raise ConfigError(
                    f"{path}: region {name!r} has within_km, which needs 'home'"
                )
    providers: dict[str, ProviderSettings] = {
        name: _provider(name, data.pop(name, None), path) for name in PAID_PROVIDERS
    }
    _no_provider_keys_outside_their_table(data, path)
    return Settings(
        path=path,
        options=data,
        home=home,
        regions={**BUILT_IN_REGIONS, **regions},
        providers=providers,
    )


def apply_defaults(settings: Settings, parsers: Mapping[str, argparse.ArgumentParser]):
    """Set the file's option values as defaults of each parser that has the option.

    A key no parser has, a key of a required option, or a value of the wrong
    type raises ``ConfigError``.
    """
    # Config keys are exactly the option names (ADR 0007), so the parsers'
    # actions are the schema. ``_actions`` is private argparse API and may
    # change with a Python release; the tests cover this lookup.
    actions = {
        name: {
            a.dest: a
            for a in parser._actions
            if a.default is not argparse.SUPPRESS and not a.required
        }
        for name, parser in parsers.items()
    }
    defaults: dict[str, dict[str, object]] = {name: {} for name in parsers}
    for key, value in settings.options.items():
        owners = [name for name in parsers if key in actions[name]]
        if not owners:
            raise ConfigError(f"{settings.path}: unknown key {key!r}")
        for name in owners:
            defaults[name][key] = _value(key, actions[name][key], value, settings.path)
    for name, parser in parsers.items():
        parser.set_defaults(**defaults[name])


def _value(key: str, action: argparse.Action, value: object, path: Path | None):
    if action.nargs == 0:  # on/off options
        if isinstance(value, bool):
            return value
        raise ConfigError(f"{path}: {key!r} must be true or false")
    if action.type in (int, float):
        allowed = (int, float) if action.type is float else int
        if isinstance(value, allowed) and not isinstance(value, bool):
            return float(value) if action.type is float else int(value)
        raise ConfigError(f"{path}: {key!r} must be a number")
    if isinstance(value, list) and all(isinstance(item, str) for item in value):
        value = ",".join(value)
    if not isinstance(value, str):
        raise ConfigError(f"{path}: {key!r} must be a string or a list of strings")
    if action.type is Path:
        return Path(value).expanduser()
    if action.choices is not None and value not in action.choices:
        raise ConfigError(
            f"{path}: {key!r} must be one of {', '.join(map(str, action.choices))}"
        )
    return value


def _no_unknown_keys(table: dict, allowed: set[str], name: str, path: Path) -> None:
    for key in table:
        if key not in allowed:
            raise ConfigError(f"{path}: unknown key {key!r} in {name}")


def _provider(name: str, value: object, path: Path) -> ProviderSettings:
    if value is None:
        return ProviderSettings()
    if not isinstance(value, dict):
        raise ConfigError(f"{path}: {name!r} must be a table [{name}]")
    _no_unknown_keys(value, {"api_key", "max_requests", "fallback"}, f"[{name}]", path)
    api_key = value.get("api_key")
    if api_key is not None and not (isinstance(api_key, str) and api_key.strip()):
        raise ConfigError(f"{path}: api_key in [{name}] must be a non-empty string")
    max_requests = value.get("max_requests", 10)
    if (
        not isinstance(max_requests, int)
        or isinstance(max_requests, bool)
        or max_requests < 0
    ):
        raise ConfigError(
            f"{path}: max_requests in [{name}] must be a whole number of 0 or more"
        )
    fallback = value.get("fallback", True)
    if not isinstance(fallback, bool):
        raise ConfigError(f"{path}: fallback in [{name}] must be true or false")
    return ProviderSettings(
        api_key=api_key.strip() if api_key else None,
        max_requests=max_requests,
        fallback=fallback,
    )


def _no_provider_keys_outside_their_table(
    data: Mapping[str, object], path: Path
) -> None:
    """A provider's option name is no top-level key; its value goes in the table."""
    for key in data:
        for name in PAID_PROVIDERS:
            if key.startswith(f"{name}_"):
                raise ConfigError(
                    f"{path}: {key!r} belongs in the table [{name}] as "
                    f"{key.removeprefix(f'{name}_')!r}"
                )


def _home(value: object, path: Path) -> Coordinate | None:
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ConfigError(f"{path}: 'home' needs the numbers lat and lon")
    _no_unknown_keys(value, {"lat", "lon"}, "'home'", path)
    lat, lon = value.get("lat"), value.get("lon")
    if (
        not isinstance(lat, int | float)
        or not isinstance(lon, int | float)
        or isinstance(lat, bool)
        or isinstance(lon, bool)
    ):
        raise ConfigError(f"{path}: 'home' needs the numbers lat and lon")
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):  # NaN and inf fail too
        raise ConfigError(
            f"{path}: 'home' needs lat within -90..90 and lon within -180..180"
        )
    return Coordinate(float(lat), float(lon))


def _regions(value: object, path: Path) -> dict[str, Region]:
    if not isinstance(value, dict):
        raise ConfigError(f"{path}: 'regions' must be a table of [regions.<name>]")
    regions = {}
    for name, region in value.items():
        if name in BUILT_IN_REGIONS:
            raise ConfigError(f"{path}: region {name!r} is built in")
        # --region takes a comma-separated list of names.
        if not name or "," in name or name != name.strip():
            raise ConfigError(
                f"{path}: region name {name!r} must not be empty, contain a "
                "comma or start or end with whitespace"
            )
        if not isinstance(region, dict):
            raise ConfigError(f"{path}: region {name!r} must be a table")
        _no_unknown_keys(
            region,
            {"countries", "continents", "airports", "within_km"},
            f"[regions.{name}]",
            path,
        )
        regions[name] = Region(
            countries=frozenset(_codes(name, "countries", region, path)),
            continents=frozenset(_codes(name, "continents", region, path)),
            airports=tuple(dict.fromkeys(_codes(name, "airports", region, path))),
            within_km=_within_km(name, region.get("within_km"), path),
        )
        own = regions[name]
        if not (own.countries or own.continents or own.airports or own.within_km):
            raise ConfigError(
                f"{path}: region {name!r} needs countries, continents, airports "
                "or within_km"
            )
    return regions


def _codes(name: str, key: str, region: dict, path: Path) -> list[str]:
    """The upper-cased codes of a region's list ``key``; unknown codes are
    warned about per run, not here (ADR 0016)."""
    value = region.get(key, [])
    if not (isinstance(value, list) and all(isinstance(code, str) for code in value)):
        raise ConfigError(f"{path}: region {name!r} needs a list of {key}")
    if not all(code.strip() for code in value):
        raise ConfigError(f"{path}: region {name!r} has an empty code in {key}")
    return [code.strip().upper() for code in value]


def _within_km(name: str, value: object, path: Path) -> float | None:
    if value is None:
        return None
    if (
        not isinstance(value, int | float)
        or isinstance(value, bool)
        or not math.isfinite(value)
        or value <= 0
    ):
        raise ConfigError(
            f"{path}: region {name!r} needs within_km as a positive number"
        )
    return float(value)
