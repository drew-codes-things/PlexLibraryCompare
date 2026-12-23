import contextlib
import ipaddress
import os
import secrets
import tempfile
from datetime import datetime, timezone
from functools import wraps
from urllib.parse import urlsplit

from dotenv import load_dotenv
from flask import Flask, Response, abort, jsonify, redirect, render_template, request, session

import air_dates
import db
from jobs import Checker
from scanner import MOVIE
from settings import library_pairs, refresh_minutes
from signin import SIGN_IN_PATHS, OwnerAccount, PasswordAuth, add_sign_in_pages

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
load_dotenv(os.path.join(BASE_DIR, ".env"))

app = Flask(__name__)
app.secret_key = (os.getenv("SECRET_KEY") or "").strip() or secrets.token_hex(32)
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["SESSION_COOKIE_SECURE"] = (os.getenv("SESSION_COOKIE_SECURE") or "false").strip().lower() == "true"

WEB_USERNAME = (os.getenv("WEB_USERNAME") or "").strip()
WEB_PASSWORD = (os.getenv("WEB_PASSWORD") or "").strip()
ALLOW_INSECURE = (os.getenv("ALLOW_INSECURE") or "false").strip().lower() == "true"
SECURE_COOKIE_CHOICES = ("auto", "true", "false")
OWN_SESSION_COOKIE = "plexcompare_session"
OWNER_FILE_NAME = "owner.json"
SECRET_FILE_NAME = "secret_key"
SECRET_BYTES = 32
MISDIRECTED_REQUEST = 421
WRONG_HOST_TEXT = ("Plex Library Compare does not answer on that host name: it answers on the names in ALLOWED_HOSTS, "
                   "or with it empty on localhost, IP addresses and this machine's name.")

SHOW_TABS = (
    ("coming-up", "Coming up"),
    ("missing-seasons", "Seasons"),
    ("episode-gaps", "Episodes"),
    ("high-only", None),
    ("low-only", None),
    ("duplicates", "Duplicates"),
    ("scan-status", "Status"),
)
TABS_WITHOUT_MOVIES = ("coming-up", "missing-seasons", "episode-gaps")
STATUSES_OF_PAGE = {
    "missing-seasons": ("season_mismatch", "match_complete"),
    "in-both": ("match_complete",),
    "high-only": ("high_only",),
    "low-only": ("missing_in_high",),
}

checker = Checker(refresh_minutes())


def auth_enabled():
    return bool(WEB_USERNAME and WEB_PASSWORD)


def sign_in_method():
    if auth_enabled():
        return "basic"
    if ALLOW_INSECURE:
        return "proxy"
    return "builtin"


def state_dir():
    return os.path.dirname(os.path.abspath(db.DB_PATH))


def read_secure_cookies():
    choice = (os.getenv("SECURE_COOKIES") or "auto").strip().lower()
    if choice not in SECURE_COOKIE_CHOICES:
        raise SystemExit(f"SECURE_COOKIES must be one of {', '.join(SECURE_COOKIE_CHOICES)}, got {choice!r}")
    return choice


def read_list(name):
    return tuple(part.strip() for part in (os.getenv(name) or "").split(",") if part.strip())


def has_host_bits(entry):
    try:
        ipaddress.ip_network(entry, strict=True)
    except ValueError:
        return True
    return False


def read_trusted_proxies():
    if sign_in_method() != "builtin":
        return ()
    entries = read_list("TRUSTED_PROXIES")
    for entry in entries:
        try:
            network = ipaddress.ip_network(entry, strict=False)
        except ValueError as error:
            raise SystemExit(f"TRUSTED_PROXIES has {entry!r}, which is not an address or network") from error
        if has_host_bits(entry):
            raise SystemExit(f"TRUSTED_PROXIES has {entry!r}, which has host bits set; write {network} for the network "
                             f"or {entry.split('/')[0]} for one address")
        if network.num_addresses > 1 and not network.is_private:
            raise SystemExit(f"TRUSTED_PROXIES has {entry!r}, which reaches public addresses; list the proxy's own address "
                             "or a private network")
    return entries


def usable_secret(secret, source):
    if len(secret) < SECRET_BYTES:
        raise SystemExit(f"{source} holds {len(secret)} bytes, fewer than the {SECRET_BYTES} the sign-in key needs; "
                         "set a longer SECRET_KEY, or stop the app, delete the secret_key file and start it again")
    return secret


def save_secret_file_unless_present(path):
    folder = os.path.dirname(path)
    os.makedirs(folder, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=".secret-", dir=folder)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(secrets.token_hex(SECRET_BYTES).encode())
        with contextlib.suppress(FileExistsError):
            os.link(temporary, path)
    finally:
        os.unlink(temporary)


def load_or_create_secret_file(path):
    if not os.path.exists(path):
        save_secret_file_unless_present(path)
    with open(path, "rb") as handle:
        return usable_secret(handle.read(), path)


def sign_in_secret():
    if sign_in_method() != "builtin":
        return secrets.token_hex(SECRET_BYTES).encode()
    configured = (os.getenv("SECRET_KEY") or "").strip()
    if configured:
        return usable_secret(configured.encode(), "SECRET_KEY")
    return load_or_create_secret_file(os.path.join(state_dir(), SECRET_FILE_NAME))


OWN_SIGN_IN = PasswordAuth(OwnerAccount(os.path.join(state_dir(), OWNER_FILE_NAME)), sign_in_secret(),
                           OWN_SESSION_COOKIE, read_secure_cookies(), read_list("ALLOWED_HOSTS"),
                           trusted_proxies=read_trusted_proxies())
add_sign_in_pages(app, OWN_SIGN_IN, "Plex Library Compare")
PAGE_PATHS = frozenset({"/", "/in-both"} | {f"/{slug}" for slug, _ in SHOW_TABS})


@app.before_request
def hide_sign_in_pages_unless_used():
    if request.path in SIGN_IN_PATHS and sign_in_method() != "builtin":
        abort(404)
    return None


@app.before_request
def refuse_foreign_host_names():
    if sign_in_method() != "basic" and not OWN_SIGN_IN.accepts_host(request.host):
        return Response(WRONG_HOST_TEXT, status=MISDIRECTED_REQUEST, mimetype="text/plain")
    return None


def refuse_signed_out_visitor():
    if request.method == "GET" and request.path in PAGE_PATHS:
        return redirect(OWN_SIGN_IN.entry_path(), code=303)
    return Response("Sign in first.", status=401, mimetype="text/plain")


def constant_time_equals(left, right):
    return secrets.compare_digest(left.encode("utf-8"), right.encode("utf-8"))


def requires_auth(view_func):
    @wraps(view_func)
    def wrapped(*args, **kwargs):
        method = sign_in_method()
        if method == "proxy":
            return view_func(*args, **kwargs)
        if method == "builtin":
            if OWN_SIGN_IN.user_for(request.remote_addr or "", request.headers) is None:
                return refuse_signed_out_visitor()
            return view_func(*args, **kwargs)
        auth = request.authorization
        if auth and constant_time_equals(auth.username or "", WEB_USERNAME) and constant_time_equals(auth.password or "", WEB_PASSWORD):
            return view_func(*args, **kwargs)
        return Response(
            "Authentication required",
            status=401,
            headers={"WWW-Authenticate": 'Basic realm="Plex Library Compare"'},
        )
    return wrapped


@app.after_request
def set_security_headers(resp):
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["X-Frame-Options"] = "DENY"
    resp.headers["Referrer-Policy"] = "no-referrer"
    resp.headers.setdefault(
        "Content-Security-Policy",
        "default-src 'self'; img-src 'self' data: https://static.tvmaze.com; frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
    )
    return resp


def get_csrf_token():
    token = session.get("_csrf_token")
    if not token:
        token = secrets.token_urlsafe(32)
        session["_csrf_token"] = token
    return token


def has_valid_csrf(submitted_token):
    expected = session.get("_csrf_token")
    if not expected or not submitted_token:
        return False
    return constant_time_equals(expected, submitted_token)


@app.route("/health")
def health():
    return Response('{"status": "ok"}', mimetype="application/json")


def in_ranges(numbers, prefix="", width=0):
    ranges = []
    for number in sorted(numbers):
        if ranges and number == ranges[-1][1] + 1:
            ranges[-1][1] = number
        else:
            ranges.append([number, number])

    def written(first, last):
        start = f"{prefix}{first:0{width}d}"
        return start if first == last else f"{start} to {last:0{width}d}"

    return [written(first, last) for first, last in ranges]


@app.template_filter("seasons")
def written_seasons(numbers):
    specials = ["Specials"] if 0 in numbers else []
    return specials + in_ranges([number for number in numbers if number], "Season ")


@app.template_filter("episodes")
def written_episodes(numbers):
    return in_ranges(numbers, "E", 2)


@app.template_filter("code")
def episode_code(episode):
    return f"S{episode['season']:02d}E{episode['number']:02d}"


@app.template_filter("when")
def written_time(text):
    return datetime.fromisoformat(text).astimezone().strftime("%d %b %Y, %H:%M") if text else ""


@app.template_filter("clock")
def written_clock(text):
    return f"{datetime.fromisoformat(text).astimezone():%H:%M}"


@app.template_filter("short_day")
def written_short_day(day):
    return f"{day.day} {day:%B}"


app.add_template_filter(air_dates.local_day, "local_day")


@app.template_filter("day")
def written_day(day):
    return f"{day:%A} {day.day} {day:%B}"


def chosen_pair():
    pairs = library_pairs()
    number = request.args.get("pair", type=int)
    return next((pair for pair in pairs if pair.number == number), pairs[0])


def tabs_for(pair, is_movies):
    names = {"high-only": f"Only in {pair.high}", "low-only": f"Only in {pair.low}"}
    tabs = [(slug, label or names[slug]) for slug, label in SHOW_TABS]
    if not is_movies:
        return tabs
    return [("in-both", "In both")] + [tab for tab in tabs if tab[0] not in TABS_WITHOUT_MOVIES]


def render_page(template, active_tab, load):
    pair = chosen_pair()
    finished = checker.status()["finished"]
    with db.connect() as conn:
        db.claim_old_runs(conn, library_pairs())
        run = db.get_latest_run(conn, pair, status="success")
        last_run = db.get_latest_run(conn, pair)
        is_movies = bool(run and run["media_type"] == MOVIE)
        tabs = tabs_for(pair, is_movies)
        if active_tab not in dict(tabs):
            return redirect(f"/{tabs[0][0]}?pair={pair.number}")
        content = load(conn, run, pair) if run else {}
        checked_at = db.get_note(conn, "air_dates_checked_at")
        air_error = db.get_note(conn, "air_dates_error")
    return render_template(
        template,
        **content,
        tabs=tabs,
        active_tab=active_tab,
        page_title=dict(tabs)[active_tab],
        pairs=library_pairs(),
        pair=pair,
        run=run,
        last_run=last_run,
        is_movies=is_movies,
        air_dates_checked_at=checked_at,
        air_dates_error=air_error,
        csrf_token=get_csrf_token(),
        finished=finished,
        can_sign_out=sign_in_method() == "builtin",
    )


@app.route("/")
@requires_auth
def index():
    return redirect("/coming-up")


@app.route("/coming-up")
@requires_auth
def coming_up_page():
    def load(conn, run, pair):
        return air_dates.coming_up(db.get_shows(conn, run["id"]), db.get_links(conn), db.get_air_shows(conn), datetime.now(timezone.utc))
    return render_page("coming_up.html", "coming-up", load)


def comparisons_page(slug):
    def load(conn, run, pair):
        return {"rows": db.get_comparisons(conn, run["id"], statuses=STATUSES_OF_PAGE[slug])}
    return render_page("comparison.html", slug, load)


@app.route("/missing-seasons")
@requires_auth
def missing_seasons():
    return comparisons_page("missing-seasons")


@app.route("/in-both")
@requires_auth
def in_both():
    return comparisons_page("in-both")


@app.route("/high-only")
@requires_auth
def high_only():
    return comparisons_page("high-only")


@app.route("/low-only")
@requires_auth
def low_only():
    return comparisons_page("low-only")


@app.route("/episode-gaps")
@requires_auth
def episode_gaps_page():
    def load(conn, run, pair):
        return {"rows": db.get_episode_mismatches(conn, run["id"])}
    return render_page("episodes.html", "episode-gaps", load)


@app.route("/duplicates")
@requires_auth
def duplicates_page():
    def load(conn, run, pair):
        return {"groups": db.get_duplicates(conn, run["id"])}
    return render_page("duplicates.html", "duplicates", load)


@app.route("/scan-status")
@requires_auth
def scan_status():
    def load(conn, run, pair):
        return {}
    return render_page("status.html", "scan-status", load)


def _redirect_after_scan_request():
    page = urlsplit(request.referrer or "").path
    if page not in PAGE_PATHS - {"/"}:
        page = "/scan-status"
    return redirect(f"{page}?pair={chosen_pair().number}")


def _start_background_scan():
    return checker.request_scan()


@app.route("/scan-progress")
@requires_auth
def scan_progress_endpoint():
    return jsonify(checker.status())


@app.route("/scan", methods=["POST"])
@requires_auth
def trigger_scan():
    if not has_valid_csrf(request.form.get("csrf_token")):
        return Response("Invalid CSRF token", status=403)
    _start_background_scan()
    return _redirect_after_scan_request()


def needs_first_scan(conn):
    pairs = library_pairs()
    db.claim_old_runs(conn, pairs)
    runs = [db.get_latest_run(conn, pair, status="success") for pair in pairs]
    return any(run is None or run["media_type"] is None for run in runs)


if __name__ == "__main__":
    bind_host = os.getenv("BIND_HOST", "127.0.0.1")
    bind_port = int(os.getenv("PORT", "5001"))
    method = sign_in_method()

    with db.connect() as conn:
        db.close_unfinished_runs(conn)
        is_first_scan_needed = needs_first_scan(conn)
    if is_first_scan_needed:
        print("Checking your Plex libraries in the background...")
        _start_background_scan()
    checker.start()

    print("Plex Library Comparison Tool")
    print(f"   -> Web UI: http://{bind_host}:{bind_port}")
    if method == "proxy":
        print("ALLOW_INSECURE=true: Plex Library Compare has no sign-in of its own; the proxy in front must sign people in.")
    if method == "builtin" and OWN_SIGN_IN.needs_setup():
        OWN_SIGN_IN.setup_code()
    app.run(host=bind_host, port=bind_port, debug=False)
