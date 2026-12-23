from datetime import date, datetime, timedelta

import db
from compare import normalize_title

CATALOGUE_MAX_AGE = timedelta(hours=6)
RECENTLY_CHECKED = timedelta(minutes=5)
ENDED_SHOW_MAX_AGE = timedelta(days=7)
AIR_DATE_TOLERANCE = timedelta(days=1)
DAYS_IN_WEEK = 7
GROUPS = ("Today", "Tomorrow", "This week", "Later")


def link_shows(library_shows, catalogue):
    by_id = {}
    by_name = {}
    for entry in catalogue:
        for source in ("tvdb", "imdb"):
            if entry[source]:
                by_id[source, entry[source]] = entry["tvmaze_id"]
        by_name.setdefault((normalize_title(entry["name"]), entry["year"]), set()).add(entry["tvmaze_id"])

    links = {}
    for show in library_shows:
        known_ids = [by_id[pair] for pair in show["external_ids"].items() if pair in by_id]
        same_name = by_name.get((normalize_title(show["title"]), show["year"]), set()) if show["year"] else set()
        if known_ids:
            links[show["match_key"]] = known_ids[0]
        elif len(same_name) == 1 and not show["external_ids"].get("tvdb"):
            links[show["match_key"]] = next(iter(same_name))
    return links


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
    db.save_links(conn, link_shows(library_shows, catalogue))

    links = db.get_links(conn)
    wanted = sorted({links[show["match_key"]] for show in library_shows if show["match_key"] in links})
    known = db.get_air_shows(conn)
    due = [tvmaze_id for tvmaze_id in wanted if _is_due(known.get(tvmaze_id), now)]
    for position, tvmaze_id in enumerate(due, start=1):
        details = client.show(tvmaze_id)
        if details is not None:
            db.save_air_show(conn, details, now)
        if on_progress:
            on_progress(position, len(due))
    db.set_note(conn, "air_dates_checked_at", now.isoformat())


def airs_at(episode):
    return datetime.fromisoformat(episode["airs_at"])


def next_episode(episodes, now):
    return min((episode for episode in episodes if airs_at(episode) > now), key=airs_at, default=None)


def new_episodes(library_show, episodes, now):
    aired = sorted((episode for episode in episodes if airs_at(episode) <= now), key=airs_at)
    if library_show["newest_date"]:
        newest = date.fromisoformat(library_show["newest_date"])
        return [episode for episode in aired if date.fromisoformat(episode["date"]) > newest + AIR_DATE_TOLERANCE]
    if not library_show["newest_episode"]:
        return aired
    return [episode for episode in aired if (episode["season"], episode["number"]) > tuple(library_show["newest_episode"])]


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
