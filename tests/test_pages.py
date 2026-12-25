import html
import re
from datetime import datetime, timedelta, timezone

import pytest

import app
import db
import jobs
from compare import compare_libraries
from settings import LibraryPair
from tvmaze import TvMazeError

SHOWS = LibraryPair(1, "Shows", "Shows - High")
MOVIES = LibraryPair(2, "Movies", "Movies - High")
NASTY = '"><script>alert(1)</script>'


def item(title, library, quality=None, seasons=()):
    return {"rating_key": 1, "title": title, "year": 2025, "library_name": library, "plex_web_url": "https://app.plex.tv/x", "match_key": f"{title.lower()}::2025",
            "external_ids": {}, "quality": quality, "seasons": [
                {"season_rating_key": 1, "season_number": number, "season_title": "", "episode_count": len(numbers), "episode_numbers": numbers, "episode_dates": {}}
                for number, numbers in seasons]}


def save(conn, pair, media_type, low, high):
    run_id = db.start_scan_run(conn, pair)
    db.save_shows(conn, run_id, low + high)
    db.save_comparisons(conn, run_id, compare_libraries(low, high))
    db.finish_scan_run(conn, run_id, "success", low_show_count=len(low), high_show_count=len(high), media_type=media_type)


@pytest.fixture
def web(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "compare.db"))
    monkeypatch.setattr(app, "ALLOW_INSECURE", True)
    monkeypatch.setattr(app, "WEB_USERNAME", "")
    monkeypatch.setattr(app, "library_pairs", lambda: [SHOWS, MOVIES])
    with db.connect() as conn:
        save(conn, SHOWS, "show",
             [item("Made Up", "Shows", seasons=[(0, [1]), (1, [1, 2, 3, 5]), (2, [1])]), item(NASTY, "Shows")],
             [item("Made Up", "Shows - High", seasons=[(1, [1])])])
        save(conn, MOVIES, "movie", [item("Film", "Movies", "1080")], [item("Film", "Movies - High", "4k")])
        airs_at = datetime.now(timezone.utc) + timedelta(days=3)
        db.save_links(conn, {"made up::2025": 7})
        db.save_air_show(conn, {"tvmaze_id": 7, "name": "Made Up", "status": "Running", "url": None, "image": None, "channel": "Channel", "episodes": [
            {"season": 2, "number": 2, "name": "", "date": airs_at.date().isoformat(), "airs_at": airs_at.isoformat(), "has_time": True}]}, airs_at)
    return app.app.test_client()


def text_of(answer):
    assert answer.status_code == 200
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", answer.text)))


def test_coming_up_names_the_next_episode(web):
    assert "Made Up S02E02 in 3 days" in text_of(web.get("/coming-up"))


def test_a_failed_first_lookup_does_not_promise_dates(web):
    with db.connect() as conn:
        db.set_note(conn, "air_dates_error", "TVmaze could not be reached.")
    assert "from the last time it worked" in text_of(web.get("/coming-up"))
    with db.connect() as conn:
        db.drop_links(conn, ["made up::2025"])
    page = text_of(web.get("/coming-up"))
    assert "No air dates yet" in page
    assert "last time it worked" not in page and "in a minute" not in page


def test_seasons_and_episodes_are_written_in_ranges(web):
    seasons = text_of(web.get("/missing-seasons"))
    assert "Specials" in seasons and "Season 2" in seasons and "Some episodes" in seasons
    assert "E02 to 03 E05" in text_of(web.get("/episode-gaps"))


def test_movies_show_quality_and_no_seasons(web):
    page = text_of(web.get("/in-both?pair=2"))
    assert "1080" in page and "4k" in page and "Coming up" not in page
    assert web.get("/coming-up?pair=2").headers["Location"] == "/in-both?pair=2"


@pytest.mark.parametrize("path", ["/coming-up", "/missing-seasons", "/episode-gaps", "/low-only", "/high-only", "/duplicates", "/scan-status"])
def test_titles_are_escaped_and_no_page_needs_inline_code(web, path):
    answer = web.get(path)
    assert answer.status_code == 200
    assert "<script>alert" not in answer.text
    assert not re.search(r"\s(?:style|on\w+)=|<script(?! src=)|<style", answer.text)
    assert "unsafe-inline" not in answer.headers["Content-Security-Policy"]


def test_an_unknown_pair_falls_back_to_the_first(web):
    assert "Made Up" in text_of(web.get("/coming-up?pair=99"))


class Failing:
    def __init__(self, error):
        self.error = error

    def shows_with_upcoming_episodes(self):
        raise self.error


def test_recheck_updates_air_dates_before_and_after_the_libraries(web, monkeypatch):
    done = []
    monkeypatch.setattr(jobs.air_dates, "refresh", lambda *args, **kwargs: done.append("dates"))
    checker = jobs.Checker(60, scan=lambda **kwargs: done.append("libraries"))
    checker.check_once()
    assert done == ["dates"]
    assert checker.request_scan() and not checker.request_scan()
    checker.check_once()
    assert done == ["dates", "dates", "libraries", "dates"]
    assert checker.status() == {"doing": None, "library": None, "done": 0, "total": 0, "scan_wanted": False, "finished": 2}


@pytest.mark.parametrize("error, words", [(TvMazeError("TVmaze is busy."), "TVmaze is busy."), (KeyError("x"), "the app's log says what")])
def test_a_failed_air_date_check_is_said_and_the_libraries_are_still_read(web, error, words):
    done = []
    checker = jobs.Checker(60, client=Failing(error), scan=lambda **kwargs: done.append("libraries"))
    checker.request_scan()
    checker.check_once()
    assert done == ["libraries"]
    assert words in text_of(web.get("/coming-up"))
