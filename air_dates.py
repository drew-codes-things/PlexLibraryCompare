import logging
from datetime import date, datetime, timedelta

import db
from compare import normalize_title
from tvmaze import TvMazeError, TvMazeUnreachable

CATALOGUE_MAX_AGE = timedelta(hours=6)
RECENTLY_CHECKED = timedelta(minutes=5)
ENDED_SHOW_MAX_AGE = timedelta(days=7)
EPISODES_COMPARED = 3
SAME_NUMBER_TOLERANCE = timedelta(days=14)
AIR_DATE_TOLERANCE = timedelta(days=1)
DAYS_IN_WEEK = 7
ID_SOURCES = ("tvdb", "imdb")
FAILURES_BEFORE_GIVING_UP = 3
GROUPS = ("Today", "Tomorrow", "This week", "Later")


def _has_other_id(show, entry):
    return any(show["external_ids"].get(source) and entry.get(source) and show["external_ids"][source] != entry[source] for source in ID_SOURCES)


def _shares_an_id(show, entry):
    return any(entry.get(source) and show["external_ids"].get(source) == entry[source] for source in ID_SOURCES)


def _is_another_show(shows, entry):
    return any(_has_other_id(show, entry) for show in shows) and not any(_shares_an_id(show, entry) for show in shows)


def link_shows(library_shows, catalogue):
    by_id = {}
    by_name = {}
    for entry in catalogue:
        for source in ID_SOURCES:
            if entry[source]:
                by_id[source, entry[source]] = entry["tvmaze_id"]
        by_name.setdefault((normalize_title(entry["name"]), entry["year"]), []).append(entry)

    links = {}
    for show in library_shows:
        known_ids = [by_id[source, show["external_ids"].get(source)] for source in ID_SOURCES if (source, show["external_ids"].get(source)) in by_id]
        same_name = by_name.get((normalize_title(show["title"]), show["year"]), []) if show["year"] else []
        if known_ids:
            links[show["match_key"]] = known_ids[0]
        elif len(same_name) == 1 and not _has_other_id(show, same_name[0]):
            links[show["match_key"]] = same_name[0]["tvmaze_id"]
    return links


def _update_links(conn, library_shows, catalogue):
    links = link_shows(library_shows, catalogue)
    announced = {entry["tvmaze_id"] for entry in catalogue}
    saved = db.get_links(conn)
    air_shows = db.get_air_shows(conn)
    unmatched = {}
    for show in library_shows:
        if show["match_key"] in saved and show["match_key"] not in links:
            unmatched.setdefault(show["match_key"], []).append(show)
    db.drop_links(conn, [match_key for match_key, shows in unmatched.items()
                         if saved[match_key] in announced or _is_another_show(shows, air_shows.get(saved[match_key], {}))])
    db.save_links(conn, links)


def _is_due(air_show, now):
    if air_show is None:
        return True
    age = now - air_show["checked_at"]
    is_over = air_show["status"] == "Ended" and next_episode(air_show["episodes"], now) is None
    return age >= (ENDED_SHOW_MAX_AGE if is_over else RECENTLY_CHECKED)


def refresh(conn, client, now, on_progress=None):
    library_shows = db.get_tracked_shows(conn)
    if not library_shows:
        return
    catalogue, fetched_at = db.get_catalogue(conn)
    if catalogue is None or now - fetched_at >= CATALOGUE_MAX_AGE:
        catalogue = client.shows_with_upcoming_episodes()
        db.save_catalogue(conn, catalogue, now)
    _update_links(conn, library_shows, catalogue)

    links = db.get_links(conn)
    wanted = sorted({links[show["match_key"]] for show in library_shows if show["match_key"] in links})
    known = db.get_air_shows(conn)
    due = [tvmaze_id for tvmaze_id in wanted if _is_due(known.get(tvmaze_id), now)]
    failures_in_a_row = 0
    unreachable = None
    has_answered = False
    for position, tvmaze_id in enumerate(due, start=1):
        try:
            details = client.show(tvmaze_id)
            failures_in_a_row = 0
            has_answered = True
        except TvMazeError as error:
            if isinstance(error, TvMazeUnreachable):
                unreachable = error
            else:
                has_answered = True
            failures_in_a_row += 1
            if failures_in_a_row == min(FAILURES_BEFORE_GIVING_UP, len(wanted)):
                raise
            logging.warning("Air dates of TVmaze show %s were not updated: %s", tvmaze_id, error)
            details = None
        if details is not None:
            db.save_air_show(conn, details, now)
        if on_progress:
            on_progress(position, len(due))
    if unreachable and not has_answered:
        raise unreachable
    db.set_note(conn, "air_dates_checked_at", now.isoformat())


def airs_at(episode):
    return datetime.fromisoformat(episode["airs_at"])


def next_episode(episodes, now):
    return min((episode for episode in episodes if airs_at(episode) > now), key=airs_at, default=None)


def _is_numbered_alike(owned, episodes):
    announced = {(episode["season"], episode["number"]): date.fromisoformat(episode["date"]) for episode in episodes}
    newest = sorted((code for code, day in owned.items() if day), reverse=True)[:EPISODES_COMPARED]
    if not newest:
        return True
    if newest[0] not in announced:
        return False
    days_apart = [abs(announced[code] - date.fromisoformat(owned[code])) for code in newest if code in announced]
    return days_apart[0] <= SAME_NUMBER_TOLERANCE and min(days_apart) <= AIR_DATE_TOLERANCE


def new_episodes(library_show, episodes, now):
    owned = library_show["episodes"]
    aired = sorted((episode for episode in episodes if airs_at(episode) <= now), key=airs_at)
    if not owned:
        return aired
    if _is_numbered_alike(owned, episodes):
        return [episode for episode in aired if (episode["season"], episode["number"]) > max(owned)]
    last_day = date.fromisoformat(max(day for day in owned.values() if day))
    return [episode for episode in aired if date.fromisoformat(episode["date"]) > last_day + AIR_DATE_TOLERANCE]


def local_day(episode):
    if episode["has_time"]:
        return airs_at(episode).astimezone().date()
    return date.fromisoformat(episode["date"])


def _group_of(days):
    if days <= 0:
        return "Today"
    if days == 1:
        return "Tomorrow"
    return "This week" if days < DAYS_IN_WEEK else "Later"


def countdown(days):
    if days <= 0:
        return "today"
    return "tomorrow" if days == 1 else f"in {days} days"


def coming_up(library_shows, links, air_shows, now):
    today = now.astimezone().date()
    items = {}
    for show in library_shows:
        air_show = air_shows.get(links.get(show["match_key"]))
        if air_show is None:
            continue
        item = items.setdefault(air_show["tvmaze_id"], {
            "title": show["title"],
            "year": show["year"],
            "air_show": air_show,
            "next": next_episode(air_show["episodes"], now),
            "holdings": [],
        })
        item["holdings"].append({
            "library": show["library_name"],
            "plex_url": show["plex_web_url"],
            "new": new_episodes(show, air_show["episodes"], now),
        })

    for item in items.values():
        item["last_aired"] = max((airs_at(holding["new"][-1]) for holding in item["holdings"] if holding["new"]), default=None)
        if item["next"]:
            item["day"] = local_day(item["next"])
            item["countdown"] = countdown((item["day"] - today).days)

    to_add = sorted((item for item in items.values() if item["last_aired"]), key=lambda item: item["last_aired"], reverse=True)
    groups = {name: [] for name in GROUPS}
    for item in sorted((item for item in items.values() if item["next"]), key=lambda item: airs_at(item["next"])):
        groups[_group_of((item["day"] - today).days)].append(item)
    return {"to_add": to_add, "groups": [(name, groups[name]) for name in GROUPS if groups[name]]}
