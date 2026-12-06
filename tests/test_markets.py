from flight_search.markets import load_markets


def test_market_snapshot_is_complete_and_unique():
    markets = load_markets()
    assert len(markets) == 189
    assert markets[0].code == "AF"
    assert markets[-1].code == "ZW"
    assert len({market.code for market in markets}) == len(markets)
    assert all(len(market.code) == 2 and market.code.isupper() for market in markets)
    assert all(market.name for market in markets)
