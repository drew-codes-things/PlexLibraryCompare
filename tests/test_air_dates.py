from datetime import datetime, timedelta, timezone

import pytest

import air_dates
import db
from settings import LibraryPair
from tvmaze import TvMazeError

NOW = datetime(2026, 12, 23, 12, 0, tzinfo=timezone.utc)
PAIR = LibraryPair(1, "Shows", "Shows - High")


def episode(number, days, season=1, has_time=True):
    airs_at = NOW + timedelta(days=days)
    return {"season": season, "number": number, "name": "", "date": airs_at.date().isoformat(), "airs_at": airs_at.isoformat(), "has_time": has_time}


def library_show(title="Made Up", year=2025, library="Shows", ids=None, newest_date=None, newest_episode=None):
    return {"title": title, "year": year, "library_name": library, "plex_web_url": "https://app.plex.tv/x", "match_key": f"{title.lower()}::{year}",
            "external_ids": ids or {}, "newest_date": newest_date, "newest_episode": newest_episode}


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


def test_the_name_counts_only_with_the_same_year_and_one_match():
    assert linked(library_show(title="Made-Up!"), entry(1)) == 1
    assert linked(library_show(year=1999), entry(1)) is None
    assert linked(library_show(year=None), entry(1, year=None)) is None
    assert linked(library_show(), entry(1), entry(2)) is None


def test_new_episodes_go_by_date_when_plex_knows_it_even_if_numbers_differ():
    aired = [episode(1, -20, season=2), episode(2, -13, season=2), episode(3, -6, season=2), episode(4, 1, season=2)]
    show = library_show(newest_date=(NOW - timedelta(days=14)).date().isoformat(), newest_episode=(1, 14))
    assert [found["number"] for found in air_dates.new_episodes(show, aired, NOW)] == [3]


def test_new_episodes_go_by_number_without_dates():
    aired = [episode(1, -20), episode(2, -13), episode(3, -6), episode(4, 1)]
    assert [found["number"] for found in air_dates.new_episodes(library_show(newest_episode=(1, 2)), aired, NOW)] == [3]
    assert len(air_dates.new_episodes(library_show(), aired, NOW)) == 3


def test_coming_up_puts_each_show_under_its_day():
    shows = [library_show(title=name, newest_episode=(1, 1)) for name in ("Soon", "Tomorrow", "Week", "Late", "Unknown")]
    links = {show["match_key"]: number for number, show in enumerate(shows[:4])}
    air_shows = {number: air_show([episode(2, days, has_time=False)]) | {"tvmaze_id": number} for number, days in enumerate((0.2, 1, 6, 7))}
    result = air_dates.coming_up(shows, links, air_shows, NOW)
    assert [(name, [item["title"] for item in items]) for name, items in result["groups"]] == [
        ("Today", ["Soon"]), ("Tomorrow", ["Tomorrow"]), ("This week", ["Week"]), ("Later", ["Late"])]
    assert result["to_add"] == []


def test_each_library_says_what_it_lacks():
    shows = [library_show(newest_episode=(1, 1)), library_show(library="Shows - High", newest_episode=(1, 2))]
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


def save_library(conn, *titles):
    run_id = db.start_scan_run(conn, PAIR)
    db.save_shows(conn, run_id, [library_show(title=title) | {"rating_key": 1, "quality": None, "seasons": [
        {"season_rating_key": 1, "season_number": 1, "season_title": "Season 1", "episode_count": 1, "episode_numbers": [1], "newest_date": None}]}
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


def test_a_failed_refresh_keeps_the_old_dates(conn):
    save_library(conn, "Made Up")
    air_dates.refresh(conn, FakeClient({7: air_show([episode(2, 3)])}, [entry(7)]), NOW)
    with pytest.raises(TvMazeError):
        air_dates.refresh(conn, FakeClient({}, []), NOW + timedelta(hours=1))
    assert db.get_air_shows(conn)[7]["episodes"] == [episode(2, 3)]
