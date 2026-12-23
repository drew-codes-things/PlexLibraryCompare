import os
import re
from dataclasses import dataclass

DEFAULT_LOW_LIBRARY = "Anime Shows"
DEFAULT_HIGH_LIBRARY = "Anime Shows - High"
DEFAULT_REFRESH_MINUTES = 60
SHORTEST_REFRESH_MINUTES = 15
NUMBERED_NAME = re.compile(r"(?:LOW|HIGH)_LIBRARY_NAME_(\d+)")


class SettingsError(RuntimeError):
    pass


@dataclass(frozen=True)
class LibraryPair:
    number: int
    low: str
    high: str


def _value(env, name):
    return (env.get(name) or "").strip()


def library_pairs(env=None):
    env = os.environ if env is None else env
    pairs = [LibraryPair(1, _value(env, "LOW_LIBRARY_NAME") or DEFAULT_LOW_LIBRARY,
                         _value(env, "HIGH_LIBRARY_NAME") or DEFAULT_HIGH_LIBRARY)]
    numbers = {int(match[1]) for match in map(NUMBERED_NAME.fullmatch, env) if match}
    for number in sorted(numbers - {0, 1}):
        low, high = _value(env, f"LOW_LIBRARY_NAME_{number}"), _value(env, f"HIGH_LIBRARY_NAME_{number}")
        if not low and not high:
            continue
        if not low or not high:
            raise SettingsError(f"Set both LOW_LIBRARY_NAME_{number} and HIGH_LIBRARY_NAME_{number} in .env, or leave both empty.")
        pairs.append(LibraryPair(number, low, high))
    return pairs


def refresh_minutes(env=None):
    env = os.environ if env is None else env
    text = _value(env, "AIR_DATE_REFRESH_MINUTES")
    if not text:
        return DEFAULT_REFRESH_MINUTES
    if not text.isascii() or not text.isdigit():
        raise SettingsError("AIR_DATE_REFRESH_MINUTES in .env must be a whole number of minutes.")
    return max(SHORTEST_REFRESH_MINUTES, int(text))
