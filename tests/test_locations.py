import pytest
from sdm.locations import resolve_location, LocationNotFound


def test_turkey_resolves_to_the_verified_code():
    """2792 — код із живих прогонів."""
    assert resolve_location("Turkey") == 2792


def test_lookup_is_case_and_space_insensitive():
    assert resolve_location("  united KINGDOM ") == 2826


def test_unknown_location_raises_instead_of_guessing():
    with pytest.raises(LocationNotFound, match="Atlantis"):
        resolve_location("Atlantis")


@pytest.mark.parametrize("alias", ["US", "us", "USA", "u.s.", "United States"])
def test_us_aliases_resolve(alias):
    assert resolve_location(alias) == 2840


@pytest.mark.parametrize("alias,code", [("UK", 2826), ("gb", 2826), ("DE", 2276), ("TR", 2792)])
def test_iso_aliases_resolve(alias, code):
    assert resolve_location(alias) == code
