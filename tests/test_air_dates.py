from datetime import datetime, timedelta, timezone

import pytest

import air_dates
import db
from settings import LibraryPair
from tvmaze import TvMazeError, TvMazeUnreachable

NOW = datetime(2026, 12, 23, 12, 0, tzinfo=timezone.utc)
PAIR = LibraryPair(1, "Shows", "Shows - High")


def episode(number, days, season=1, has_time=True):
    airs_at = NOW + timedelta(days=days)
    return {"season": season, "number": number, "name": "", "date": airs_at.date().isoformat(), "airs_at": airs_at.isoformat(), "has_time": has_time}


def day(days):
    return (NOW + timedelta(days=days)).date().isoformat()


def library_show(title="Made Up", year=2025, library="Shows", ids=None, episodes=None):
    return {"title": title, "year": year, "library_name": library, "plex_web_url": "https://app.plex.tv/x", "match_key": f"{title.lower()}::{year}",
            "external_ids": ids or {}, "episodes": episodes or {}}


def entry(tvmaze_id, name="Made Up", year=2025, tvdb=None, imdb=None):
    return {"tvmaze_id": tvmaze_id, "name": name, "year": year, "tvdb": tvdb, "imdb": imdb}


def air_show(episodes, status="Running", checked_at=NOW):
    return {"tvmaze_id": 7, "name": "Made Up", "status": status, "url": None, "image": None, "channel": None, "episodes": episodes, "checked_at": checked_at}


def linked(show, *entries):
    return air_dates.link_shows([show], entries).get(show["match_key"])


def test_the_id_wins_over_another_show_with_the_same_name():
    assert linked(library_show(ids={"tvdb": "111"}), entry(1), entry(2, name="Other Name", tvdb="111")) == 2


def test_a_show_with_another_id_is_not_linked_by_its_name():
    assert linked(library_show(ids={"tvdb": "999"}), entry(1, tvdb="111")) is None


def test_an_id_that_the_list_lacks_does_not_stand_in_the_way():
    assert linked(library_show(ids={"tvdb": "999"}), entry(1)) == 1
    assert linked(library_show(ids={"imdb": "tt9"}), entry(1, imdb="tt1")) is None


def test_the_name_counts_only_with_the_same_year_and_one_match():
    assert linked(library_show(title="Made-Up!"), entry(1)) == 1
    assert linked(library_show(year=1999), entry(1)) is None
    assert linked(library_show(year=None), entry(1, year=None)) is None
    assert linked(library_show(), entry(1), entry(2)) is None


def test_new_episodes_go_by_date_when_plex_knows_it_even_if_numbers_differ():
    aired = [episode(1, -20, season=2), episode(2, -13, season=2), episode(3, -6, season=2), episode(4, 1, season=2)]
    show = library_show(episodes={(1, 13): day(-20), (1, 14): day(-14)})
    assert [found["number"] for found in air_dates.new_episodes(show, aired, NOW)] == [3]


def test_new_episodes_go_by_number_without_dates():
    aired = [episode(1, -20), episode(2, -13), episode(3, -6), episode(4, 1)]
    assert [found["number"] for found in air_dates.new_episodes(library_show(episodes={(1, 2): None}), aired, NOW)] == [3]
    assert len(air_dates.new_episodes(library_show(), aired, NOW)) == 3


def test_owned_episodes_without_a_date_are_not_new():
    aired = [episode(1, -90), episode(2, -83)] + [episode(number, -30 + 7 * number, season=2) for number in (1, 2, 3, 4)]
    show = library_show(episodes={(1, 1): day(-90), (1, 2): day(-83), (2, 1): None, (2, 2): None, (2, 3): None})
    assert [found["number"] for found in air_dates.new_episodes(show, aired, NOW)] == [4]


def test_the_rest_of_a_season_that_came_out_in_one_day_is_new():
    aired = [episode(number, -5) for number in range(1, 9)]
    assert len(air_dates.new_episodes(library_show(episodes={(1, 1): day(-5)}), aired, NOW)) == 7


def test_the_next_day_of_a_daily_show_is_new():
    aired = [episode(number, number - 5) for number in range(1, 5)]
    assert [found["number"] for found in air_dates.new_episodes(library_show(episodes={(1, 3): day(-2)}), aired, NOW)] == [4]


def weekly(codes):
    return {code: day(7 * position - 200) for position, code in enumerate(codes)}


def season(number, length):
    return [(number, episode_number) for episode_number in range(1, length + 1)]


@pytest.mark.parametrize("plex, tvmaze, owned, missing", [
    (season(1, 24), season(1, 12) + season(2, 12), 24, 0),
    (season(1, 24), season(1, 12) + season(2, 12), 20, 4),
    (season(1, 24), season(1, 12) + season(2, 12), 10, 14),
    (season(1, 3) + season(2, 3) + season(3, 18), season(1, 3) + season(2, 3) + season(3, 9) + season(4, 9), 24, 0),
    (season(1, 12) + season(2, 12), season(1, 24), 22, 2),
    (season(1, 6) + season(2, 3), season(1, 3) + season(2, 3) + season(3, 3), 9, 0),
])
def test_seasons_that_are_split_differently_are_compared_by_date(plex, tvmaze, owned, missing):
    days = list(weekly(plex).values())
    announced = [episode(number, -200 + 7 * position, season=season_number) for position, (season_number, number) in enumerate(tvmaze)]
    assert [found["date"] for found in air_dates.new_episodes(library_show(episodes=dict(zip(plex[:owned], days))), announced, NOW)] == days[owned:]
    assert len(days) - owned == missing


def test_coming_up_puts_each_show_under_its_day():
    shows = [library_show(title=name, episodes={(1, 1): None}) for name in ("Soon", "Tomorrow", "Week", "Late", "Unknown")]
    links = {show["match_key"]: number for number, show in enumerate(shows[:4])}
    air_shows = {number: air_show([episode(2, days, has_time=False)]) | {"tvmaze_id": number} for number, days in enumerate((0.2, 1, 6, 7))}
    result = air_dates.coming_up(shows, links, air_shows, NOW)
    assert [(name, [item["title"] for item in items]) for name, items in result["groups"]] == [
        ("Today", ["Soon"]), ("Tomorrow", ["Tomorrow"]), ("This week", ["Week"]), ("Later", ["Late"])]
    assert result["to_add"] == []


def test_each_library_says_what_it_lacks():
    shows = [library_show(episodes={(1, 1): None}), library_show(library="Shows - High", episodes={(1, 2): None})]
    result = air_dates.coming_up(shows, {shows[0]["match_key"]: 7}, {7: air_show([episode(1, -9), episode(2, -2), episode(3, 5)])}, NOW)
    assert [(holding["library"], len(holding["new"])) for holding in result["to_add"][0]["holdings"]] == [("Shows", 1), ("Shows - High", 0)]


class FakeClient:
    def __init__(self, shows, catalogue):
        self.shows = shows
        self.catalogue = catalogue
        self.asked = []

    def shows_with_upcoming_episodes(self):
        self.asked.append("schedule")
        return self.catalogue

    def show(self, tvmaze_id):
        self.asked.append(tvmaze_id)
        if tvmaze_id not in self.shows:
            raise TvMazeError("TVmaze could not be reached.")
        found = dict(self.shows[tvmaze_id])
        del found["checked_at"]
        return found


@pytest.fixture
def conn(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "compare.db"))
    with db.connect() as conn:
        yield conn


def save_library(conn, *titles, ids=None):
    run_id = db.start_scan_run(conn, PAIR)
    db.save_shows(conn, run_id, [library_show(title=title, ids=ids) | {"rating_key": 1, "quality": None, "seasons": [
        {"season_rating_key": 1, "season_number": 1, "season_title": "Season 1", "episode_count": 1, "episode_numbers": [1], "episode_dates": {}}]}
        for title in titles])
    db.finish_scan_run(conn, run_id, "success", media_type="show")


def test_refresh_asks_only_what_is_due(conn):
    save_library(conn, "Made Up", "Not Coming")
    client = FakeClient({7: air_show([episode(2, 3)])}, [entry(7), entry(8, name="Not Mine")])
    air_dates.refresh(conn, client, NOW)
    air_dates.refresh(conn, client, NOW + timedelta(minutes=1))
    assert client.asked == ["schedule", 7]
    air_dates.refresh(conn, client, NOW + timedelta(hours=1))
    assert client.asked == ["schedule", 7, 7]
    air_dates.refresh(conn, client, NOW + timedelta(hours=7))
    assert client.asked == ["schedule", 7, 7, "schedule", 7]


def test_a_show_stays_followed_after_its_last_episode(conn):
    save_library(conn, "Made Up")
    client = FakeClient({7: air_show([episode(2, 1)], status="Ended")}, [entry(7)])
    air_dates.refresh(conn, client, NOW)
    client.catalogue = []
    later = NOW + timedelta(days=2)
    air_dates.refresh(conn, client, later)
    shows = db.get_tracked_shows(conn)
    assert len(air_dates.coming_up(shows, db.get_links(conn), db.get_air_shows(conn), later)["to_add"]) == 1
    asked = len(client.asked)
    air_dates.refresh(conn, client, later + timedelta(hours=1))
    assert len(client.asked) == asked


def test_one_broken_show_does_not_stop_the_others(conn):
    save_library(conn, "Broken", "Made Up")
    client = FakeClient({7: air_show([episode(2, 3)])}, [entry(1, name="Broken"), entry(7)])
    air_dates.refresh(conn, client, NOW)
    assert client.asked == ["schedule", 1, 7] and list(db.get_air_shows(conn)) == [7]


def test_one_show_that_keeps_failing_is_no_failure_of_the_whole_check(conn):
    save_library(conn, "Broken", "Made Up")
    client = FakeClient({7: air_show([episode(2, 3)])}, [entry(1, name="Broken"), entry(7)])
    air_dates.refresh(conn, client, NOW)
    air_dates.refresh(conn, client, NOW + timedelta(minutes=1))
    assert client.asked == ["schedule", 1, 7, 1]


def test_a_link_goes_when_the_saved_show_has_another_id(conn):
    save_library(conn, "Made Up", ids={"tvdb": "2"})
    db.save_links(conn, {"made up::2025": 5})
    db.save_air_show(conn, {"tvmaze_id": 5, "status": "Running", "episodes": [], "tvdb": "1", "imdb": None}, NOW)
    air_dates.refresh(conn, FakeClient({}, []), NOW)
    assert db.get_links(conn) == {}


@pytest.mark.parametrize("saved_ids", [{"tvdb": "2", "imdb": "tt9"}, {"tvdb": "2", "imdb": None}])
def test_a_link_stays_while_one_id_is_the_same(conn, saved_ids):
    save_library(conn, "Made Up", ids={"tvdb": "2", "imdb": "tt1"})
    db.save_links(conn, {"made up::2025": 5})
    db.save_air_show(conn, {"tvmaze_id": 5, "status": "Running", "episodes": []} | saved_ids, NOW)
    air_dates.refresh(conn, FakeClient({}, []), NOW)
    assert db.get_links(conn) == {"made up::2025": 5}


def test_a_link_stays_when_only_one_library_has_a_wrong_id():
    entry_5 = entry(5, tvdb="2")
    right, wrong = library_show(ids={"tvdb": "2"}), library_show(ids={"tvdb": "3"})
    assert not air_dates._is_another_show([wrong, right], entry_5) and air_dates._is_another_show([wrong], entry_5)


def test_it_is_said_when_tvmaze_can_not_be_reached_for_any_show(conn):
    save_library(conn, "One", "Two")
    client = FakeClient({}, [entry(1, name="One"), entry(2, name="Two")])
    client.show = lambda tvmaze_id: {"tvmaze_id": tvmaze_id, "status": "Running" if tvmaze_id == 1 else "Ended", "episodes": []}
    air_dates.refresh(conn, client, NOW)

    def unreachable(tvmaze_id):
        raise TvMazeUnreachable("TVmaze could not be reached.")

    client.show = unreachable
    with pytest.raises(TvMazeUnreachable):
        air_dates.refresh(conn, client, NOW + timedelta(hours=1))


@pytest.mark.parametrize("days_off", [-3, 8])
def test_a_wrong_date_in_plex_does_not_change_what_is_new(days_off):
    aired = [episode(number, 7 * number - 60) for number in range(1, 9)]
    owned = {(1, number): day(7 * number - 60) for number in range(1, 7)} | {(1, 7): day(7 * 7 - 60 + days_off)}
    assert [found["number"] for found in air_dates.new_episodes(library_show(episodes=owned), aired, NOW)] == [8]


@pytest.mark.parametrize("shift, owned_until, missing", [(1, 8, 0), (-1, 7, 1), (2, 8, 0), (-2, 7, 1)])
def test_a_weekly_show_that_plex_numbers_differently_is_compared_by_date(shift, owned_until, missing):
    aired = [episode(number, 7 * number - 60) for number in range(1, 9)]
    owned = {(1, number - shift): day(7 * number - 60) for number in range(4, owned_until + 1)}
    assert len(air_dates.new_episodes(library_show(episodes=owned), aired, NOW)) == missing


def test_a_season_that_plex_leaves_out_of_its_count_is_compared_by_date():
    codes = season(1, 3) + season(2, 4) + season(3, 1)
    aired = [episode(number, 7 * position - 60, season=season_number) for position, (season_number, number) in enumerate(codes)]
    owned = {(1, 1): day(-60), (1, 2): day(-53), (1, 3): day(-46), (2, 1): day(-11)}
    assert air_dates.new_episodes(library_show(episodes=owned), aired, NOW) == []


def test_an_old_episode_with_a_late_date_hides_nothing():
    aired = [episode(number, 7 * number - 60) for number in range(1, 9)]
    owned = {(1, 1): day(-1)} | {(1, number): day(7 * number - 60) for number in range(2, 7)}
    assert [found["number"] for found in air_dates.new_episodes(library_show(episodes=owned), aired, NOW)] == [7, 8]


def test_a_link_goes_when_the_id_turns_out_to_be_another(conn):
    save_library(conn, "Made Up")
    db.save_links(conn, {"made up::2025": 5, "gone::2025": 5})
    air_dates.refresh(conn, FakeClient({}, [entry(5, name="Other")]), NOW)
    assert db.get_links(conn) == {"gone::2025": 5}


def test_a_failed_refresh_keeps_the_old_dates(conn):
    save_library(conn, "Made Up")
    air_dates.refresh(conn, FakeClient({7: air_show([episode(2, 3)])}, [entry(7)]), NOW)
    with pytest.raises(TvMazeError):
        air_dates.refresh(conn, FakeClient({}, []), NOW + timedelta(hours=1))
    assert db.get_air_shows(conn)[7]["episodes"] == [episode(2, 3)]
