from tqdm import tqdm

SHOW = "show"
MOVIE = "movie"
EXTERNAL_SOURCES = ("tvdb", "imdb", "tmdb")
RESOLUTION_ORDER = ("sd", "480", "576", "720", "1080", "2k", "4k", "8k")


def extract_seasons(show):
    seasons = []
    for season in show.seasons():
        if season.index is None:
            continue
        episodes = season.episodes()
        episode_numbers = sorted(e.index for e in episodes if e.index is not None)
        episode_dates = {e.index: e.originallyAvailableAt.date().isoformat() for e in episodes if e.index is not None and e.originallyAvailableAt}
        seasons.append({
            "season_rating_key": season.ratingKey,
            "season_number": season.index,
            "season_title": season.title,
            "episode_count": len(episodes),
            "episode_numbers": episode_numbers,
            "episode_dates": episode_dates,
        })
    return seasons


def extract_external_ids(item):
    ids = {}
    for guid in item.guids or []:
        source, _, value = guid.id.partition("://")
        if source in EXTERNAL_SOURCES and value:
            ids.setdefault(source, value)
    return ids


def best_quality(movie):
    found = [str(media.videoResolution).lower() for media in movie.media if media.videoResolution]
    return max(found, key=lambda name: RESOLUTION_ORDER.index(name) if name in RESOLUTION_ORDER else -1, default=None)


def extract_item(item, library_name, media_type):
    return {
        "rating_key": item.ratingKey,
        "title": item.title,
        "year": getattr(item, "year", None),
        "library_name": library_name,
        "plex_web_url": item.getWebURL(),
        "external_ids": extract_external_ids(item),
        "quality": best_quality(item) if media_type == MOVIE else None,
        "seasons": extract_seasons(item) if media_type == SHOW else [],
    }


def scan_library(section, on_progress=None, show_cli_progress=True):
    items = section.search(libtype=section.type)
    total = len(items)
    scanned = []
    iterator = tqdm(items, desc=f"Scanning {section.title}", unit=section.type, disable=not show_cli_progress)
    for i, item in enumerate(iterator, start=1):
        scanned.append(extract_item(item, section.title, section.type))
        if on_progress:
            on_progress(section.title, i, total)
    return scanned
