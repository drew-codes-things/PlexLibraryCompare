import gzip
import http.client
import json
import time
import urllib.error
import urllib.request

ADDRESS = "https://api.tvmaze.com"
SECONDS_BETWEEN_REQUESTS = 0.55
SECONDS_WHEN_BUSY = 10
TRIES = 4
TIMEOUT_SECONDS = 60


class TvMazeError(RuntimeError):
    pass


class TvMaze:
    def __init__(self, open_url=urllib.request.urlopen, sleep=time.sleep, clock=time.monotonic):
        self._open_url = open_url
        self._sleep = sleep
        self._clock = clock
        self._last_request = None

    def _wait_for_turn(self):
        if self._last_request is not None:
            wait = self._last_request + SECONDS_BETWEEN_REQUESTS - self._clock()
            if wait > 0:
                self._sleep(wait)
        self._last_request = self._clock()

    def _get(self, path):
        request = urllib.request.Request(ADDRESS + path, headers={"User-Agent": "plex-library-compare", "Accept-Encoding": "gzip"})
        for _ in range(TRIES):
            self._wait_for_turn()
            try:
                with self._open_url(request, timeout=TIMEOUT_SECONDS) as response:
                    body = response.read()
                    if response.headers.get("Content-Encoding") == "gzip":
                        body = gzip.decompress(body)
                    return json.loads(body)
            except urllib.error.HTTPError as error:
                if error.code == http.HTTPStatus.NOT_FOUND:
                    return None
                if error.code != http.HTTPStatus.TOO_MANY_REQUESTS:
                    raise TvMazeError(f"TVmaze answered with error {error.code}.") from error
                self._sleep(SECONDS_WHEN_BUSY)
            except (OSError, EOFError, ValueError, http.client.HTTPException) as error:
                raise TvMazeError("TVmaze could not be reached.") from error
        raise TvMazeError("TVmaze is busy.")

    def shows_with_upcoming_episodes(self):
        shows = {}
        for episode in self._get("/schedule/full") or []:
            show = episode["_embedded"]["show"]
            if is_numbered_episode(episode):
                shows.setdefault(show["id"], {
                    "tvmaze_id": show["id"],
                    "name": show["name"],
                    "year": year_of(show.get("premiered")),
                    "tvdb": text_or_none((show.get("externals") or {}).get("thetvdb")),
                    "imdb": text_or_none((show.get("externals") or {}).get("imdb")),
                })
        return list(shows.values())

    def show(self, tvmaze_id):
        found = self._get(f"/shows/{int(tvmaze_id)}?embed=episodes")
        if found is None:
            return None
        channel = found.get("network") or found.get("webChannel") or {}
        return {
            "tvmaze_id": found["id"],
            "name": found["name"],
            "status": found.get("status"),
            "url": safe_address(found.get("url"), "https://www.tvmaze.com/"),
            "image": safe_address((found.get("image") or {}).get("medium"), "https://static.tvmaze.com/"),
            "channel": channel.get("name"),
            "episodes": [
                {
                    "season": episode["season"],
                    "number": episode["number"],
                    "name": episode.get("name") or "",
                    "date": episode["airdate"],
                    "airs_at": episode["airstamp"],
                    "has_time": bool(episode.get("airtime")),
                }
                for episode in found["_embedded"]["episodes"] if is_numbered_episode(episode)
            ],
        }


def is_numbered_episode(episode):
    return bool(episode.get("type") == "regular" and episode.get("number") and episode.get("airdate") and episode.get("airstamp"))


def year_of(date):
    return int(date[:4]) if date else None


def text_or_none(value):
    return str(value) if value else None


def safe_address(address, start):
    return address if address and address.startswith(start) else None
