import pytest

from settings import LibraryPair, SettingsError, library_pairs, refresh_minutes


def test_without_names_the_anime_libraries_are_compared():
    assert library_pairs({}) == [LibraryPair(1, "Anime Shows", "Anime Shows - High")]


def test_numbered_pairs_follow_the_first_and_empty_ones_are_left_out():
    env = {"LOW_LIBRARY_NAME": "TV", "HIGH_LIBRARY_NAME": "TV 4K", "LOW_LIBRARY_NAME_2": "", "HIGH_LIBRARY_NAME_2": "",
           "LOW_LIBRARY_NAME_10": "Kids", "HIGH_LIBRARY_NAME_10": "Kids 4K", "LOW_LIBRARY_NAME_3": "Movies", "HIGH_LIBRARY_NAME_3": "Movies 4K"}
    assert library_pairs(env) == [LibraryPair(1, "TV", "TV 4K"), LibraryPair(3, "Movies", "Movies 4K"), LibraryPair(10, "Kids", "Kids 4K")]


def test_half_a_pair_is_refused():
    with pytest.raises(SettingsError, match="HIGH_LIBRARY_NAME_2"):
        library_pairs({"LOW_LIBRARY_NAME_2": "Movies"})


@pytest.mark.parametrize("text, minutes", [("", 60), ("90", 90), ("1", 15)])
def test_refresh_minutes(text, minutes):
    assert refresh_minutes({"AIR_DATE_REFRESH_MINUTES": text}) == minutes


def test_refresh_minutes_must_be_a_number():
    with pytest.raises(SettingsError):
        refresh_minutes({"AIR_DATE_REFRESH_MINUTES": "often"})
