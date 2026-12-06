"""``--exclude-countries`` reaches the destination choice, in any case.

The rule itself, which parts of a choice it leaves out, is tested in
``test_destinations``.
"""

from __future__ import annotations

from airport_factory import airport

from flight_search import cli

# LED (RU) and MSQ (BY) lie in europe, as do FRA (DE), AMS (NL), IST (TR) and
# LIS (PT).
AIRPORTS = (
    airport("FRA", "DE", "EU"),
    airport("AMS", "NL", "EU"),
    airport("IST", "TR", "AS"),
    airport("LED", "RU", "EU"),
    airport("MSQ", "BY", "EU"),
    airport("LIS", "PT", "EU", lat=38.77, lon=-9.13),
)


def test_exclude_countries_leaves_those_countries_out(capsys, monkeypatch):
    monkeypatch.setattr(cli, "load_airports", lambda include_small=False: AIRPORTS)

    args = ["airports", "--region", "europe", "--exclude-countries", "ru,By"]
    assert cli.main(args) == 0
    out = capsys.readouterr().out.split()

    assert {a.iata for a in AIRPORTS if a.iata in out} == {"FRA", "AMS", "IST", "LIS"}
