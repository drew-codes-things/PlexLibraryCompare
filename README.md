<div align="center">

# Plex Library Compare

**Compares two Plex libraries (a low-bitrate and a high-bitrate copy), shows what each one lacks, and tells you when the next episode of your shows comes out and which new episodes you don't have yet. Works with TV and movie libraries.**

[![Python](https://img.shields.io/badge/python-3.10+-blue?style=flat-square&logo=python&logoColor=white)](https://www.python.org/)
[![Flask](https://img.shields.io/badge/flask-web%20ui-lightgrey?style=flat-square&logo=flask)](https://flask.palletsprojects.com/)

</div>

---

## Overview

**Run it with one command: `python app.py`.** It reads two Plex libraries,
compares them, looks up air dates, and shows the result on a web page:

- **Coming up** - first the episodes that are out but not in your library
  yet, then the next episode of each show: today, tomorrow, this week, later
- **Seasons** and **Episodes** - what one library has and the other lacks
- **Only in ...** - titles that are in just one of the two
- **Duplicates** - titles that are in the same library more than once
- **In both** - for movie libraries: the quality of each copy

`LOW_LIBRARY_NAME` / `HIGH_LIBRARY_NAME` can be any two libraries of the same
kind: TV with TV, or movies with movies. Add `LOW_LIBRARY_NAME_2` /
`HIGH_LIBRARY_NAME_2` (then `_3` and so on) for more pairs and pick one at the
top of the page.

It only reads from Plex. It never adds, changes or deletes anything there.

---

## Air dates

Air dates come from [TVmaze](https://www.tvmaze.com/) (free, no account,
[CC BY-SA](https://creativecommons.org/licenses/by-sa/4.0/)). The app downloads
TVmaze's list of all announced episodes and looks for your shows in it on your
own computer, by the TVDB or IMDb id that Plex keeps, or else by exact title and
year. After that it asks TVmaze only for the shows it found, by number. Your
list of shows is not sent.

They are updated when the app starts, every hour while it runs
(`AIR_DATE_REFRESH_MINUTES`), and before and after every **Recheck**. A newly
announced show can take up to a day to appear, because TVmaze renews that list
once a day.

An episode counts as new when it comes after the newest one you have, by season
and episode number, or by date when Plex and TVmaze number a show differently.
Times are those of the computer the app runs on. Shows that have ended, or have no date announced, are not listed.

---

## How It Works

### scan.py

- Connects to Plex using `PLEX_TOKEN` (your personal Plex account token) and
  `PLEX_SERVER_NAME` (resolved via `MyPlexAccount`, so you don't need to know
  the server's IP/URL)
- Reads every pair of libraries named in `.env`, with a `tqdm` progress bar
  per library so you can see it's working on large libraries. A pair that
  cannot be read is reported and does not stop the others
- Normalizes titles (case, punctuation, whitespace, unicode) and matches shows
  across libraries by title + year
- Computes, per show: `match_complete`, `season_mismatch`, `missing_in_high`
  (exists only in the low library), or `high_only` (exists only in the high
  library)
- For seasons that exist in both libraries, compares exact episode numbers
  (not just counts) to find episode-level gaps - e.g. low has episodes 1-25
  but high only has 1-20, so 21-25 are flagged as missing in high
- Finds duplicate shows within the same library (same normalized title + year)
- Writes everything to `plex_compare.db` under one `scan_runs` row, so each
  scan is a clean, inspectable snapshot
- Updates the air dates

You normally don't need to run this directly - `app.py` runs it for you (see
below). It's here as a standalone entrypoint for scheduled scans (e.g.
Windows Task Scheduler, cron) so the database stays fresh without needing the
web UI open:

```bash
python scan.py
```

### app.py

**This is the only command you need day-to-day: `python app.py`.**

- On startup, if a pair has not been read yet (or only by an older version),
  it is read in the background
- Flask server binding to `BIND_HOST` (default `127.0.0.1`) on `PORT`
  (default `5001`)
- **Recheck** in the header reads Plex and the air dates again. Progress is
  shown at the top of every page, and the page updates when it is done
- Copy title (clipboard) and Open in Plex (direct deep link via
  `getWebURL()`) actions on every row
- Its own sign-in, on by default (see [First run and sign-in](#first-run-and-sign-in));
  HTTP Basic Auth instead when `WEB_USERNAME` / `WEB_PASSWORD` are set
- Security headers (CSP, `X-Content-Type-Options`, `X-Frame-Options`,
  `Referrer-Policy`) on every response; CSRF token on the scan-trigger form;
  a `/health` endpoint returns `{"status":"ok"}`

---

## Setup

### 1. Install dependencies

```bash
pip install -r requirements.txt
```

Requires: `flask`, `plexapi`, `python-dotenv`, `markupsafe`, `tqdm`

### 2. Configure environment

Copy `.env.example` to `.env` and fill in your values:

```env
PLEX_TOKEN=your_plex_user_token_here
PLEX_SERVER_NAME=YourServerName

LOW_LIBRARY_NAME=Anime Shows
HIGH_LIBRARY_NAME=Anime Shows - High
LOW_LIBRARY_NAME_2=
HIGH_LIBRARY_NAME_2=
AIR_DATE_REFRESH_MINUTES=60

WEB_USERNAME=
WEB_PASSWORD=
BIND_HOST=127.0.0.1
PORT=5001
ALLOW_INSECURE=false
```

Leave `WEB_USERNAME` and `WEB_PASSWORD` empty to use the app's own sign-in.

### 3. Start the app

```bash
python app.py
```

Then open `http://127.0.0.1:5001` in your browser and make the owner
account (see below). The first check starts by itself and can take several
minutes with large libraries. After that, press **Recheck** whenever you have
added something. Keep the app running for hourly air dates.

### First run and sign-in

Plex Library Compare has its own sign-in, switched on by default (see
"Other ways to sign in" below for the alternatives). There is one owner
account and no sign-up page.

1. Start it (`python app.py`) and open `http://127.0.0.1:5001`. With no
   account yet every page goes to **Set up**.
2. The app writes a one-time setup code to its log when it starts, a line
   like `no owner account yet: open /setup and enter the setup code ...`.
   Enter that code, a user name and a password (10 characters or more,
   twice). The code stops anyone else who reaches the page first from
   making the account, and it works once: if the owner file is ever
   deleted, the next visit to **Set up** writes a new code to the log.
3. After that, every page goes to **Sign in** until you sign in. A session
   lasts 30 days. `/signout` signs out on every device.

How it is protected:

- The password is stored as an scrypt hash in `owner.json` next to
  `plex_compare.db` (mode 600), never in plain text.
- 5 wrong passwords or setup codes from one address within 15 minutes lock
  that address out for the rest of the 15 minutes (`429`). Attempts sent
  at once are counted before they are checked, IPv6 addresses count by
  their `/64` network, and after 100 failures from everywhere within 15
  minutes each address gets one try and each network three (IPv4 by `/24`,
  IPv6 by `/48`). A right password from a locked address is refused too.
- During such an attack one wrong password from a neighbour on the same
  provider network does not keep your new browser out: that takes three
  wrong passwords within 15 minutes from three of their addresses (IPv4)
  or three of their home lines (IPv6, where a line's whole `/56` counts as
  one address).
- A browser that has signed in before keeps a signed device cookie and has
  its own 5 tries, so a stranger who locks out your address (or the
  address of the proxy in front) cannot lock you out of that browser.
  During an attack from many networks that browser is the way in.
  Making a new owner account ends every device cookie of the old one.
- The session cookie is `HttpOnly`, `SameSite=Lax` and signed with the app's
  secret key (`SECRET_KEY`, or `secret_key` next to `plex_compare.db`, made
  on first start, mode 600). It is `Secure` everywhere except plain `http`
  on `localhost`, `127.0.0.1` or `[::1]` (`SECURE_COOKIES=auto`). On a plain
  `http` address on your home network the browser drops a `Secure` cookie
  and the sign-in page says so: use https, or set `SECURE_COOKIES=false`
  there.
- Forget the password? Stop the app, delete `owner.json` next to
  `plex_compare.db`, start it again and set up a new owner with the new
  setup code from the log. Your scans stay.

Behind a reverse proxy for https, with the own sign-in still on: list the
proxy's address in `TRUSTED_PROXIES` so the lockout counts each visitor's
address from `X-Forwarded-For` instead of the proxy's (the header is read
only from those addresses), and put the public host name in
`ALLOWED_HOSTS`. By default the own sign-in answers only on `localhost`,
`127.0.0.1`, `[::1]`, IP addresses and this machine's own name; any other
`Host` gets `421`, so a web page cannot reach a copy on your machine by
DNS rebinding.

Other ways to sign in:

- `WEB_USERNAME` and `WEB_PASSWORD` set: HTTP Basic Auth with those two
  values instead (no setup page, no lockout).
- `ALLOW_INSECURE=true`: the app has no sign-in at all and leaves it to a
  reverse proxy in front that signs people in. Never set it on an address
  other people can reach directly. The host name check above stays on in
  this mode, so a web page that rebinds its own name to your machine still
  gets `421`. **Upgrading a proxy setup that already used
  `ALLOW_INSECURE=true`:** put the host name the proxy sends in
  `ALLOWED_HOSTS`, or every page answers `421`.

---

## Environment Variables

| Variable | Default | Description |
|---|---|---|
| `PLEX_TOKEN` | required | Your personal Plex `X-Plex-Token` |
| `PLEX_SERVER_NAME` | required | Name of your Plex server resource (as shown in your Plex account) |
| `LOW_LIBRARY_NAME` | `Anime Shows` | First library to compare |
| `HIGH_LIBRARY_NAME` | `Anime Shows - High` | Second library, of the same kind |
| `LOW_LIBRARY_NAME_2`, `HIGH_LIBRARY_NAME_2`, `_3` ... | _(empty)_ | More pairs to compare |
| `AIR_DATE_REFRESH_MINUTES` | `60` | How often air dates are updated while the app runs (15 or more) |
| `WEB_USERNAME` | _(empty)_ | HTTP Basic Auth username instead of the own sign-in (leave blank to use the own sign-in) |
| `WEB_PASSWORD` | _(empty)_ | HTTP Basic Auth password |
| `BIND_HOST` | `127.0.0.1` | Host to bind the Flask server to |
| `PORT` | `5001` | Port to bind the Flask server to |
| `ALLOW_INSECURE` | `false` | Set `true` only behind a reverse proxy that signs people in: the app then has no sign-in of its own but keeps the `ALLOWED_HOSTS` check |
| `SECURE_COOKIES` | `auto` | The own sign-in's cookie is `Secure` except on plain `http` to `localhost`, `127.0.0.1` or `[::1]`; `true` or `false` force it |
| `TRUSTED_PROXIES` | _(empty)_ | Own sign-in only: addresses or private networks of a reverse proxy in front, comma separated; their `X-Forwarded-For` gives the visitor's address to the lockout |
| `ALLOWED_HOSTS` | _(empty)_ | Own sign-in and `ALLOW_INSECURE=true` (not Basic Auth): the only host names the app answers on, comma separated (others get 421). Empty: `localhost`, `127.0.0.1`, `[::1]`, IP addresses and this machine's own name |
| `SESSION_COOKIE_SECURE` | `false` | Mark the session cookie `Secure` (only enable if served over HTTPS, e.g. behind a TLS-terminating reverse proxy) |
| `SECRET_KEY` | _(random per start)_ | Flask session key and the key that signs the own sign-in's cookie. Set it to any long random string so the CSRF token behind **Recheck** survives restarts. Without it the sign-in key is kept in `secret_key` next to `plex_compare.db`. With the own sign-in a key shorter than 32 bytes stops the app at start-up |
| `PLEX_COMPARE_DB_PATH` | `plex_compare.db` (next to `db.py`) | Override where the SQLite database file is stored. The owner account (`owner.json`) and `secret_key` live in the same folder |

---

## Windows Deployment

1. Install Python, create a venv, `pip install -r requirements.txt`
2. Set `PLEX_TOKEN` / `PLEX_SERVER_NAME` and the rest in `.env`
3. Run `python app.py` continuously (or as a Windows service via NSSM) - that's
   the only process you need; it scans on first run and whenever you click
   **Recheck**

Optional: if you'd rather have fresh data waiting on a schedule instead of
clicking Recheck, add a Task Scheduler entry that runs `python scan.py` on
its own (e.g. nightly). `app.py` always reads whatever the most recent
successful scan wrote, regardless of which process triggered it.

---

## License

MIT
