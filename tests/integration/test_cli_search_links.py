"""Browser links printed by the public search commands."""

import json
from urllib.parse import parse_qs, urlsplit

import pytest
from cli_runs import MODES, run_printed, weekend_args, write_config
from fake_flights import empty_detail_results

WEB_ADDRESS = "http://flightbox.example.org:8765"


def browser_link(url):
    address = urlsplit(url)
    assert f"{address.scheme}://{address.netloc}" == WEB_ADDRESS
    return parse_qs(address.query)


@pytest.mark.parametrize("mode", MODES)
def test_a_search_prints_browser_links_only_with_a_web_address(
    capsys, cache_dir, xdg_config_home, mode
):
    """The search and its flight links survive a limit on displayed results."""
    write_config(xdg_config_home, f'cache_dir = "{cache_dir}"\n')
    limit = ["--max-candidates", "8"] if mode == "roundtrip" else []
    args = weekend_args(mode, "--dest", "LIS", "--top", "1", "--quiet", *limit)
    code, stdout, err = run_printed(capsys, *args, "--format", "json")
    assert code == 0, err
    unlinked = json.loads(stdout)
    assert "web_url" not in unlinked and "web_url_reason" not in unlinked
    assert all(
        "web_url" not in hit
        for key in ("results", "best_per_city")
        for hit in unlinked[key]
    )

    code, stdout, err = run_printed(
        capsys, *args, "--web-url", WEB_ADDRESS, "--format", "json"
    )
    assert code == 0, err
    linked = json.loads(stdout)
    search_url = linked["web_url"]
    search = browser_link(search_url)
    assert search["mode"] == [mode]
    assert search["origin"] == ["FRA"]
    assert search["dest"] == ["LIS"]
    assert "flight" not in search
    assert linked["results"]
    for key in ("results", "best_per_city"):
        for hit in linked[key]:
            ids = [hit["outbound"]["flight"]]
            if mode == "roundtrip":
                ids.append(hit["return"]["flight"])
            row = browser_link(hit["web_url"])
            assert row.pop("flight") == [",".join(ids)]
            assert row == search

    code, text, err = run_printed(capsys, *args, "--web-url", WEB_ADDRESS)
    assert code == 0, err
    assert sum(search_url in line for line in text.splitlines()) == 1


@pytest.mark.parametrize("mode", MODES)
def test_a_search_without_matches_still_prints_the_search_link(
    capsys, cache_dir, transport, xdg_config_home, mode
):
    write_config(
        xdg_config_home, f'web_url = "{WEB_ADDRESS}"\ncache_dir = "{cache_dir}"\n'
    )
    transport.answer = empty_detail_results
    args = weekend_args(mode, "--dest", "LIS", "--quiet")

    code, stdout, err = run_printed(capsys, *args, "--format", "json")

    assert code == 1, err
    assert stdout, "a search without matches still has a browser link"
    result = json.loads(stdout)
    assert result["count"] == 0
    assert result["results"] == []
    assert browser_link(result["web_url"])["mode"] == [mode]
    code, text, err = run_printed(capsys, *args)
    assert code == 1, err
    assert result["web_url"] in text


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        (("--currency", "USD"), "currency"),
        (("--no-cache",), "cache"),
        (("--cache-dir",), "cache"),
        (("--cache-ttl", "60d"), "lifetime"),
    ],
    ids=["currency", "disabled-cache", "different-cache", "longer-lifetime"],
)
def test_a_search_explains_why_an_override_has_no_browser_link(
    capsys, cache_dir, xdg_config_home, tmp_path, change, reason
):
    write_config(
        xdg_config_home, f'web_url = "{WEB_ADDRESS}"\ncache_dir = "{cache_dir}"\n'
    )
    if change == ("--cache-dir",):
        change = (*change, str(tmp_path / "another-cache"))
    args = weekend_args("oneway", "--dest", "LIS", "--quiet", *change)

    code, stdout, err = run_printed(capsys, *args, "--format", "json")

    assert code == 0, err
    result = json.loads(stdout)
    assert result["web_url"] is None
    assert reason in result["web_url_reason"].lower()
    assert all(
        hit.get("web_url") is None
        for key in ("results", "best_per_city")
        for hit in result[key]
    )
    code, text, err = run_printed(capsys, *args)
    assert code == 0, err
    assert WEB_ADDRESS not in text + err
    assert reason in (text + err).lower()
