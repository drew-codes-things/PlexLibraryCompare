import gzip
import io
import json
import socket
import ssl
import threading
import urllib.error

import pytest

import tvmaze
from tvmaze import SECONDS_BETWEEN_REQUESTS, SECONDS_WHEN_BUSY, TvMaze, TvMazeError


class Answer(io.BytesIO):
    def __init__(self, data, zipped=False):
        body = json.dumps(data).encode()
        super().__init__(gzip.compress(body) if zipped else body)
        self.headers = {"Content-Encoding": "gzip"} if zipped else {}


class Site:
    def __init__(self, *answers):
        self.answers = list(answers)
        self.requests = []
        self.waits = []
        self.client = TvMaze(open_url=self.open, sleep=self.waits.append, clock=lambda: 0)

    def open(self, request, timeout):
        self.requests.append(request)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


def refusal(code):
    return urllib.error.HTTPError("https://api.tvmaze.com", code, "no", {}, None)


def episode(**changes):
    return {"type": "regular", "season": 1, "number": 2, "name": "Two", "airdate": "2026-12-24", "airtime": "20:00",
            "airstamp": "2026-12-24T11:00:00+00:00"} | changes


def show(**changes):
    return {"id": 7, "name": "Made Up", "status": "Running", "premiered": "2025-01-05", "url": "https://www.tvmaze.com/shows/7/made-up",
            "externals": {"thetvdb": 111, "imdb": "tt222"}, "image": {"medium": "https://static.tvmaze.com/a.jpg"},
            "network": None, "webChannel": {"name": "Channel"}} | changes


def test_upcoming_shows_are_listed_once_and_only_with_numbered_episodes():
    schedule = [episode(_embedded={"show": show()}), episode(number=3, _embedded={"show": show()}),
                episode(number=None, _embedded={"show": show(id=8)}), episode(type="insignificant_special", _embedded={"show": show(id=9)})]
    site = Site(Answer(schedule, zipped=True))
    assert site.client.shows_with_upcoming_episodes() == [{"tvmaze_id": 7, "name": "Made Up", "year": 2025, "tvdb": "111", "imdb": "tt222"}]


def test_a_show_without_year_ids_or_picture_is_still_read():
    bare = show(premiered=None, externals=None, image=None, webChannel=None)
    site = Site(Answer([episode(_embedded={"show": bare})]), Answer(bare | {"_embedded": {"episodes": [episode(airtime="")]}}))
    assert site.client.shows_with_upcoming_episodes()[0] == {"tvmaze_id": 7, "name": "Made Up", "year": None, "tvdb": None, "imdb": None}
    details = site.client.show(7)
    assert (details["image"], details["channel"], details["episodes"][0]["has_time"]) == (None, None, False)


def test_addresses_of_other_sites_are_left_out():
    odd = show(url="javascript:alert(1)", image={"medium": "https://elsewhere.example/a.jpg"}, _embedded={"episodes": []})
    details = Site(Answer(odd)).client.show(7)
    assert (details["url"], details["image"]) == (None, None)


def test_requests_keep_their_distance_and_name_nobody():
    site = Site(Answer([]), Answer([]))
    site.client.shows_with_upcoming_episodes()
    site.client.shows_with_upcoming_episodes()
    assert site.waits == [SECONDS_BETWEEN_REQUESTS]
    assert site.requests[0].get_header("User-agent") == "plex-library-compare"


def test_a_busy_site_is_asked_again_and_given_up_in_the_end():
    site = Site(refusal(429), Answer(show(_embedded={"episodes": []})))
    assert site.client.show(7)["name"] == "Made Up"
    assert SECONDS_WHEN_BUSY in site.waits
    with pytest.raises(TvMazeError, match="busy"):
        Site(*[refusal(429)] * 4).client.show(7)


def test_a_slow_or_endless_answer_is_given_up(monkeypatch):
    clock = iter(range(0, 10_000, 50))
    slow = Answer(show())
    slow.read1 = lambda size: b" "
    with pytest.raises(TvMazeError, match="too long"):
        TvMaze(open_url=lambda *args, **kwargs: slow, sleep=lambda seconds: None, clock=lambda: next(clock)).show(7)
    monkeypatch.setattr(tvmaze, "LARGEST_ANSWER_BYTES", 10)
    with pytest.raises(TvMazeError, match="more than expected"):
        Site(Answer(show())).client.show(7)


def test_an_answer_that_never_begins_is_given_up(monkeypatch):
    monkeypatch.setattr(tvmaze, "LONGEST_ANSWER_SECONDS", 0.1)
    never = threading.Event()
    client = TvMaze(open_url=lambda *args, **kwargs: never.wait(5), sleep=lambda seconds: None)
    with pytest.raises(TvMazeError, match="too long"):
        client.show(7)
    never.set()


def test_a_refused_certificate_counts_as_out_of_reach_and_is_named():
    refused = urllib.error.URLError(ssl.SSLCertVerificationError("no"))
    with pytest.raises(tvmaze.TvMazeUnreachable, match="certificate"):
        Site(refused).client.show(7)


def test_the_reason_is_told_when_the_site_cannot_be_reached():
    with pytest.raises(tvmaze.TvMazeUnreachable, match="could not be reached.*getaddrinfo failed"):
        Site(urllib.error.URLError(socket.gaierror(11001, "getaddrinfo failed"))).client.show(7)
    with pytest.raises(tvmaze.TvMazeUnreachable, match="could not be reached.*ConnectionResetError"):
        Site(ConnectionResetError()).client.show(7)


def test_a_computer_without_certificates_of_its_own_still_trusts_public_sites(monkeypatch):
    tvmaze.trust_public_sites.cache_clear()
    monkeypatch.setattr(ssl.SSLContext, "load_default_certs", lambda *args: None)
    seen = {}
    monkeypatch.setattr(tvmaze.urllib.request, "urlopen", lambda request, timeout, context: seen.update(context=context) or Answer([]))
    TvMaze().shows_with_upcoming_episodes()
    assert seen["context"].verify_mode == ssl.CERT_REQUIRED
    assert seen["context"].check_hostname
    assert any("ISRG Root X1" in str(root["subject"]) for root in seen["context"].get_ca_certs())


def test_a_broken_certificate_setup_only_stops_the_lookup(monkeypatch):
    def broken(*args):
        raise ssl.SSLError("not enough data")
    tvmaze.trust_public_sites.cache_clear()
    monkeypatch.setattr(ssl.SSLContext, "load_default_certs", broken)
    client = TvMaze()
    with pytest.raises(tvmaze.TvMazeUnreachable, match="not enough data"):
        client.show(7)


def test_parts_of_an_odd_kind_are_left_out():
    odd = show(premiered="soon", externals="none", image="a.jpg", network="Channel", webChannel=[], url=5)
    site = Site(Answer([episode(_embedded={"show": odd})]), Answer(odd | {"_embedded": {"episodes": []}}))
    assert site.client.shows_with_upcoming_episodes()[0] == {"tvmaze_id": 7, "name": "Made Up", "year": None, "tvdb": None, "imdb": None}
    details = site.client.show(7)
    assert (details["image"], details["channel"], details["url"]) == (None, None, None)


@pytest.mark.parametrize("answer", [{"name": "error"}, [], show(), show(_embedded=None), show(name=None, _embedded={"episodes": []})])
def test_an_odd_answer_about_a_show_is_a_tvmaze_error(answer):
    with pytest.raises(TvMazeError):
        Site(Answer(answer)).client.show(7)


def test_a_broken_zip_or_list_is_a_tvmaze_error():
    broken = Answer([], zipped=True)
    broken.getbuffer()[10:12] = b"\xff\xff"
    for answer in (broken, Answer({"message": "error"}), Answer(None)):
        with pytest.raises(TvMazeError):
            Site(answer).client.shows_with_upcoming_episodes()


@pytest.mark.parametrize("changes", [{"airstamp": "2026-12-24T11:00:00"}, {"airstamp": "soon"}, {"airstamp": None}, {"airdate": ""}, {"season": None}, {"number": "2"}])
def test_an_episode_without_a_sure_time_or_number_is_left_out(changes):
    schedule = [None, {"_embedded": None}, episode(_embedded={"show": None}), episode(**changes, _embedded={"show": show()})]
    assert Site(Answer(schedule)).client.shows_with_upcoming_episodes() == []


def test_a_missing_show_is_none_and_other_faults_are_said():
    assert Site(refusal(404)).client.show(7) is None
    with pytest.raises(TvMazeError, match="500"):
        Site(refusal(500)).client.show(7)
    with pytest.raises(TvMazeError, match="reached"):
        Site(urllib.error.URLError("no network")).client.show(7)
