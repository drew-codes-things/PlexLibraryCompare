import functools
import http.client
import json
import queue
import ssl
import threading
import time
import urllib.error
import urllib.request
import zlib
from datetime import date, datetime

import certifi

ADDRESS = "https://api.tvmaze.com"
SECONDS_BETWEEN_REQUESTS = 0.55
SECONDS_WHEN_BUSY = 10
TRIES = 4
TIMEOUT_SECONDS = 30
LONGEST_ANSWER_SECONDS = 120
LARGEST_ANSWER_BYTES = 100_000_000
CHUNK_BYTES = 65536
GZIP_WINDOW = 31


class TvMazeError(RuntimeError):
    pass


class TvMazeUnreachable(TvMazeError):
    pass


class TvMaze:
    def __init__(self, open_url=None, sleep=time.sleep, clock=time.monotonic):
        self._open_url = open_url or open_trusted
        self._sleep = sleep
        self._clock = clock
        self._last_request = None

    def _wait_for_turn(self):
        if self._last_request is not None:
            wait = self._last_request + SECONDS_BETWEEN_REQUESTS - self._clock()
            if wait > 0:
                self._sleep(wait)
        self._last_request = self._clock()

    def _read(self, response):
        started = self._clock()
        unpacker = zlib.decompressobj(GZIP_WINDOW) if response.headers.get("Content-Encoding") == "gzip" else None
        body = bytearray()
        while chunk := response.read1(CHUNK_BYTES):
            body += unpacker.decompress(chunk, LARGEST_ANSWER_BYTES) if unpacker else chunk
            if len(body) > LARGEST_ANSWER_BYTES:
                raise TvMazeError("TVmaze sent more than expected.")
            if self._clock() - started > LONGEST_ANSWER_SECONDS:
                raise TvMazeError("TVmaze took too long to answer.")
        return json.loads(body)

    def _answer(self, request):
        with self._open_url(request, timeout=TIMEOUT_SECONDS) as response:
            return self._read(response)

    def _get(self, path):
        request = urllib.request.Request(ADDRESS + path, headers={"User-Agent": "plex-library-compare", "Accept-Encoding": "gzip"})
        for _ in range(TRIES):
            self._wait_for_turn()
            try:
                return finish_in_time(lambda: self._answer(request))
            except urllib.error.HTTPError as error:
                if error.code == http.HTTPStatus.NOT_FOUND:
                    return None
                if error.code != http.HTTPStatus.TOO_MANY_REQUESTS:
                    raise TvMazeError(f"TVmaze answered with error {error.code}.") from error
                self._sleep(SECONDS_WHEN_BUSY)
            except (OSError, http.client.HTTPException) as error:
                raise TvMazeUnreachable(explain_failure(error)) from error
            except (ValueError, zlib.error) as error:
                raise TvMazeError("TVmaze sent an answer that could not be read.") from error
        raise TvMazeUnreachable("TVmaze is busy.")

    def shows_with_upcoming_episodes(self):
        schedule = self._get("/schedule/full")
        if not isinstance(schedule, list):
            raise TvMazeError("TVmaze sent an answer that could not be read.")
        shows = {}
        for episode in schedule:
            show = embedded(episode, "show")
            if is_named_show(show) and is_numbered_episode(episode):
                shows.setdefault(show["id"], {
                    "tvmaze_id": show["id"],
                    "name": show["name"],
                    "year": year_of(show.get("premiered")),
                } | outside_ids(show))
        return list(shows.values())

    def show(self, tvmaze_id):
        found = self._get(f"/shows/{int(tvmaze_id)}?embed=episodes")
        if found is None:
            return None
        episodes = embedded(found, "episodes")
        if not is_named_show(found) or not isinstance(episodes, list):
            raise TvMazeError("TVmaze sent an answer that could not be read.")
        channel = part(found, "network") or part(found, "webChannel")
        return {
            "tvmaze_id": found["id"],
            "name": found["name"],
            "status": found.get("status"),
            "url": safe_address(found.get("url"), "https://www.tvmaze.com/"),
            "image": safe_address(part(found, "image").get("medium"), "https://static.tvmaze.com/"),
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
                for episode in episodes if is_numbered_episode(episode)
            ],
        } | outside_ids(found)


@functools.cache
def trust_public_sites():
    context = ssl.create_default_context()
    context.load_verify_locations(cafile=certifi.where())
    return context


def open_trusted(request, timeout):
    return urllib.request.urlopen(request, timeout=timeout, context=trust_public_sites())


def explain_failure(error):
    reason = getattr(error, "reason", None) or error
    if isinstance(reason, ssl.SSLCertVerificationError):
        return f"This computer did not accept TVmaze's certificate ({reason}). A wrong clock or an antivirus program can cause that."
    return f"TVmaze could not be reached ({reason!r})."


def finish_in_time(work):
    outcome = queue.SimpleQueue()

    def run():
        try:
            outcome.put((work(), None))
        except Exception as error:
            outcome.put((None, error))

    threading.Thread(target=run, daemon=True).start()
    try:
        result, error = outcome.get(timeout=LONGEST_ANSWER_SECONDS)
    except queue.Empty:
        raise TvMazeUnreachable("TVmaze took too long to answer.") from None
    if error:
        raise error
    return result


def part(record, name):
    found = record.get(name)
    return found if isinstance(found, dict) else {}


def outside_ids(show):
    ids = part(show, "externals")
    return {"tvdb": text_or_none(ids.get("thetvdb")), "imdb": text_or_none(ids.get("imdb"))}


def embedded(record, name):
    parts = record.get("_embedded") if isinstance(record, dict) else None
    return parts.get(name) if isinstance(parts, dict) else None


def is_named_show(show):
    return isinstance(show, dict) and isinstance(show.get("id"), int) and isinstance(show.get("name"), str)


def is_numbered_episode(episode):
    if not isinstance(episode, dict) or episode.get("type") != "regular":
        return False
    if not isinstance(episode.get("season"), int) or not isinstance(episode.get("number"), int):
        return False
    try:
        date.fromisoformat(episode["airdate"])
        return datetime.fromisoformat(episode["airstamp"]).tzinfo is not None
    except (KeyError, TypeError, ValueError):
        return False


def year_of(day):
    try:
        return date.fromisoformat(day).year
    except (TypeError, ValueError):
        return None


def text_or_none(value):
    return str(value) if value else None


def safe_address(address, start):
    return address if isinstance(address, str) and address.startswith(start) else None
