"""Tests for B2 purchase links (SPEC-UNIFIED 5.13/6.5, POC #7)."""

from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import syncbox.purchase_links as module
from syncbox.purchase_links import CATALOG, links_for_track, purchase_links


def test_builds_both_store_urls():
    links = purchase_links("Bicep", "Glue")
    assert [link["store"] for link in links] == ["Beatport", "Bandcamp"]
    beatport, bandcamp = (urlsplit(link["url"]) for link in links)
    assert (beatport.netloc, beatport.path, parse_qs(beatport.query)) == (
        "www.beatport.com",
        "/search",
        {"q": ["bicep glue"]},
    )
    assert (bandcamp.netloc, bandcamp.path, parse_qs(bandcamp.query)) == (
        "bandcamp.com",
        "/search",
        {"q": ["bicep glue"], "item_type": ["t"]},
    )


def test_normalization_is_the_d19_pipeline():
    links = purchase_links("Rüfüs Du Sol", "Innerbloom (Frankey & Sandrino Remix)")
    assert links[0]["url"].endswith("q=rufus%20du%20sol%20innerbloom")


def test_edge_cases_never_crash_never_malform():
    cases = [
        ("Above & Beyond", "Sun & Moon"),
        ("AC/DC", "Thunderstruck"),
        ("D'Angelo", "Sugah Daddy"),
        ("A" * 300, "B" * 300),
        ("", "Strobe"),
    ]
    for artist, title in cases:
        for link in purchase_links(artist, title):
            parts = urlsplit(link["url"])
            assert parts.scheme == "https" and parts.netloc
            assert " " not in link["url"]


def test_non_latin_search_keeps_the_artist_and_title():
    links = purchase_links("宇多田ヒカル", "光")
    assert len(links) == 2
    for link in links:
        assert parse_qs(urlsplit(link["url"]).query)["q"] == ["宇多田ヒカル 光"]


def test_nothing_usable_yields_no_links():
    assert purchase_links("🎵", "🔥") == []
    assert purchase_links("", "") == []
    assert purchase_links(None, None) == []


def test_store_removal_is_data_driven():
    without_beatport = [s for s in CATALOG if s["name"] != "Beatport"]
    links = purchase_links("Bicep", "Glue", catalog=without_beatport)
    assert [link["store"] for link in links] == ["Bandcamp"]


def test_status_gate_excludes_removed_from_source():
    assert links_for_track("missing", "Bicep", "Glue")
    assert links_for_track("purchase_link_unavailable", "Bicep", "Glue")
    assert links_for_track("acquisition_failed", "Bicep", "Glue")
    assert links_for_track("removed_from_source", "Bicep", "Glue") == []
    assert links_for_track("imported", "Bicep", "Glue") == []


def test_zero_network_code_in_module():
    source = Path(module.__file__).read_text()
    for forbidden in ("urlopen", "urllib.request", "requests", "httpx", "socket"):
        assert forbidden not in source
