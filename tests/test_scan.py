from datetime import datetime
from types import SimpleNamespace

import pytest

import plexapi

import db
import scan
from settings import LibraryPair


def plex_episode(number, day):
    return SimpleNamespace(index=number, originallyAvailableAt=datetime(2026, 12, day) if day else None)


def plex_season(number, *episodes):
    return SimpleNamespace(ratingKey=number, index=number, title=f"Season {number}", episodes=lambda: list(episodes))


def plex_item(title, seasons=(), guids=(), resolutions=()):
    return SimpleNamespace(ratingKey=1, title=title, year=2025, getWebURL=lambda: "https://app.plex.tv/x", seasons=lambda: list(seasons),
                           guids=[SimpleNamespace(id=guid) for guid in guids], media=[SimpleNamespace(videoResolution=name) for name in resolutions])


class FakePlex:
    def __init__(self, **libraries):
        self.libraries = libraries
        self.library = self

    def section(self, name):
        kind, items = self.libraries[name]
        return SimpleNamespace(title=name, type=kind, search=lambda libtype: items if libtype == kind else [])


@pytest.fixture
def run(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "compare.db"))

    def start(plex, *pairs):
        monkeypatch.setattr(scan, "library_pairs", lambda: list(pairs))
        monkeypatch.setattr(scan, "get_plex", lambda: plex)
        return scan.run_scan(show_cli_progress=False)
    return start


def test_shows_keep_their_ids_and_episode_dates(run):
    show = plex_item("Made Up", [plex_season(None), plex_season(0, plex_episode(1, 22)), plex_season(1, plex_episode(1, 1), plex_episode(2, 8), plex_episode(None, None))],
                     ["plex://show/1", "tvdb://111", "imdb://tt222"])
    pair = LibraryPair(1, "Low", "High")
    summary, = run(FakePlex(Low=("show", [show]), High=("show", [])), pair)
    assert summary["error"] is None
    with db.connect() as conn:
        saved, = db.get_shows(conn, summary["run_id"])
        assert db.get_latest_run(conn, pair)["media_type"] == "show"
    assert (saved["external_ids"], saved["episodes"]) == ({"tvdb": "111", "imdb": "tt222"}, {(1, 1): "2026-12-01", (1, 2): "2026-12-08"})


def test_plexapi_does_not_ask_again_for_every_empty_value():
    assert plexapi.CONFIG.get("plexapi.autoreload", True, bool) is False


def test_movies_are_compared_with_their_best_quality(run):
    pair = LibraryPair(1, "Low", "High")
    plex = FakePlex(Low=("movie", [plex_item("Both", resolutions=["720", "1080"]), plex_item("One")]), High=("movie", [plex_item("Both", resolutions=["4k"])]))
    summary, = run(plex, pair)
    with db.connect() as conn:
        rows = {row["title"]: row for row in db.get_comparisons(conn, summary["run_id"])}
        assert db.get_tracked_shows(conn) == []
    assert (rows["Both"]["status"], rows["Both"]["low_quality"], rows["Both"]["high_quality"]) == ("match_complete", "1080", "4k")
    assert (rows["One"]["status"], rows["One"]["low_quality"]) == ("missing_in_high", None)


def test_one_wrong_pair_does_not_stop_the_others(run):
    mixed, good = LibraryPair(1, "Low", "Films"), LibraryPair(2, "Low", "High")
    first, second = run(FakePlex(Low=("show", []), High=("show", []), Films=("movie", [])), mixed, good)
    assert "different things" in str(first["error"]) and second["error"] is None
    with db.connect() as conn:
        assert db.get_latest_run(conn, mixed)["status"] == "error"


def test_an_old_database_gets_its_libraries_and_is_read_again(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "compare.db"))
    pair = LibraryPair(1, "Low", "High")
    with db.connect() as conn:
        for table, columns in db.ADDED_COLUMNS.items():
            for name in columns:
                conn.execute(f"ALTER TABLE {table} DROP COLUMN {name}")
        conn.execute("INSERT INTO scan_runs (id, started_at, status) VALUES (1, 'x', 'success')")
        for library in ("Low", "High"):
            conn.execute("INSERT INTO shows (scan_run_id, rating_key, title, library_name, match_key) VALUES (1, 1, 'A', ?, 'a')", (library,))
        conn.commit()
    with db.connect() as conn:
        db.claim_old_runs(conn, [pair])
        assert db.get_latest_run(conn, pair, status="success")["id"] == 1
        assert len(db.get_shows(conn, 1)) == 2
