import logging
import threading
from datetime import datetime, timezone

import air_dates
import db
from scan import run_scan
from tvmaze import TvMaze, TvMazeError

SECONDS_PER_MINUTE = 60
IDLE = {"doing": None, "library": None, "done": 0, "total": 0}


class Checker:
    def __init__(self, minutes_between_refreshes, client=None, scan=run_scan):
        self._seconds_between_refreshes = minutes_between_refreshes * SECONDS_PER_MINUTE
        self._client = client or TvMaze()
        self._scan = scan
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._scan_wanted = False
        self._progress = dict(IDLE)
        self._finished = 0

    def start(self):
        threading.Thread(target=self._run, daemon=True).start()

    def request_scan(self):
        with self._lock:
            if self._scan_wanted:
                return False
            self._scan_wanted = True
        self._wake.set()
        return True

    def status(self):
        with self._lock:
            return self._progress | {"scan_wanted": self._scan_wanted, "finished": self._finished}

    def _show(self, doing, library, done, total):
        with self._lock:
            self._progress = {"doing": doing, "library": library, "done": done, "total": total}

    def _run(self):
        while True:
            self._wake.clear()
            self.check_once()
            self._wake.wait(self._seconds_between_refreshes)

    def check_once(self):
        with self._lock:
            scan_wanted = self._scan_wanted
        try:
            self._refresh_air_dates()
            if scan_wanted:
                self._show("scan", None, 0, 0)
                self._scan(on_progress=lambda library, done, total: self._show("scan", library, done, total), show_cli_progress=False)
                self._refresh_air_dates()
        except Exception:
            logging.exception("The check stopped early")
        finally:
            with self._lock:
                self._progress = dict(IDLE)
                self._finished += 1
                if scan_wanted:
                    self._scan_wanted = False

    def _refresh_air_dates(self):
        self._show("air_dates", None, 0, 0)
        with db.connect() as conn:
            try:
                air_dates.refresh(conn, self._client, datetime.now(timezone.utc),
                                  on_progress=lambda done, total: self._show("air_dates", None, done, total))
                db.set_note(conn, "air_dates_error", None)
            except TvMazeError as error:
                db.set_note(conn, "air_dates_error", str(error))
            except Exception:
                logging.exception("The air dates were not updated")
                db.set_note(conn, "air_dates_error", "Something went wrong; the app's log says what.")
