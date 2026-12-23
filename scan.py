import os
import sys
import traceback
from collections import Counter
from datetime import datetime, timezone

from dotenv import load_dotenv

import air_dates
import db
from compare import build_match_key, compare_libraries
from duplicates import find_duplicate_shows
from plex_client import get_library_sections, get_plex
from scanner import scan_library
from settings import library_pairs
from tvmaze import TvMaze, TvMazeError

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
load_dotenv(os.path.join(BASE_DIR, ".env"))


def _with_match_key(shows):
    for show in shows:
        show["match_key"] = build_match_key(show["title"], show["year"])
    return shows


def _scan_pair(conn, plex, pair, on_progress, show_cli_progress):
    run_id = db.start_scan_run(conn, pair)
    try:
        low_section, high_section = get_library_sections(plex, pair)

        low_shows = _with_match_key(scan_library(low_section, on_progress=on_progress, show_cli_progress=show_cli_progress))
        high_shows = _with_match_key(scan_library(high_section, on_progress=on_progress, show_cli_progress=show_cli_progress))

        comparisons = compare_libraries(low_shows, high_shows)
        duplicates = find_duplicate_shows(low_shows + high_shows)

        db.save_shows(conn, run_id, low_shows + high_shows)
        db.save_comparisons(conn, run_id, comparisons)
        db.save_duplicates(conn, run_id, duplicates)

        db.finish_scan_run(
            conn,
            run_id,
            status="success",
            low_show_count=len(low_shows),
            high_show_count=len(high_shows),
            media_type=low_section.type,
        )

        return {
            "pair": pair,
            "run_id": run_id,
            "error": None,
            "low_show_count": len(low_shows),
            "high_show_count": len(high_shows),
            "comparison_count": len(comparisons),
            "duplicate_count": len(duplicates),
            "status_counts": Counter(c["status"] for c in comparisons),
        }
    except Exception as exc:
        conn.rollback()
        db.finish_scan_run(conn, run_id, status="error", error_message=str(exc))
        return {"pair": pair, "run_id": run_id, "error": exc}


def _record_failure(conn, pair, error):
    run_id = db.start_scan_run(conn, pair)
    db.finish_scan_run(conn, run_id, status="error", error_message=str(error))
    return {"pair": pair, "run_id": run_id, "error": error}


def run_scan(on_progress=None, show_cli_progress=True):
    pairs = library_pairs()
    with db.connect() as conn:
        try:
            plex = get_plex()
        except Exception as exc:
            return [_record_failure(conn, pair, exc) for pair in pairs]
        return [_scan_pair(conn, plex, pair, on_progress, show_cli_progress) for pair in pairs]


def _print_summary(summary):
    print("=" * 60)
    print(f"{summary['pair'].low} and {summary['pair'].high}")
    if summary["error"]:
        traceback.print_exception(summary["error"])
        return
    counts = summary["status_counts"]
    print(f"Low library:        {summary['low_show_count']}")
    print(f"High library:       {summary['high_show_count']}")
    print(f"Comparisons:        {summary['comparison_count']}")
    print(f"  match_complete    : {counts.get('match_complete', 0)}")
    print(f"  season_mismatch   : {counts.get('season_mismatch', 0)}")
    print(f"  missing_in_high   : {counts.get('missing_in_high', 0)}  (low-only)")
    print(f"  high_only         : {counts.get('high_only', 0)}")
    print(f"Duplicate groups:   {summary['duplicate_count']}")
    print(f"Scan run #{summary['run_id']} saved to {db.DB_PATH}")


def main():
    print("Plex Library Comparison Tool - Scan")
    summaries = run_scan()
    for summary in summaries:
        _print_summary(summary)

    try:
        with db.connect() as conn:
            air_dates.refresh(conn, TvMaze(), datetime.now(timezone.utc))
        print("Air dates updated.")
    except TvMazeError as exc:
        print(f"Air dates not updated: {exc}")

    if any(summary["error"] for summary in summaries):
        sys.exit(1)


if __name__ == "__main__":
    main()
