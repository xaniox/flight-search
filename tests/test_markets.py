import pytest

from flight_search.markets import load_markets, read_markets


def test_market_snapshot_is_complete():
    markets = load_markets()

    assert len(markets) == 189
    assert markets[0].code == "AF"
    assert markets[-1].code == "ZW"


@pytest.mark.parametrize(
    "text",
    [
        "code,name\nDEU,Germany\n",
        "code,name\nDE,Germany\nDE,Deutschland\n",
        "code,name\nDE,\n",
    ],
    ids=["invalid-code", "duplicate-code", "missing-name"],
)
def test_read_markets_rejects_a_malformed_row(tmp_path, text):
    path = tmp_path / "markets.csv"
    path.write_text(text, encoding="utf-8")

    with pytest.raises(ValueError, match="Malformed market row"):
        read_markets(path)
