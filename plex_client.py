import os

os.environ.setdefault("PLEXAPI_HEADER_DEVICE_NAME", "PlexCompareTool")
os.environ.setdefault("PLEXAPI_HEADER_DEVICE", "PlexCompareTool")
os.environ["PLEXAPI_PLEXAPI_AUTORELOAD"] = "false"

from plexapi.myplex import MyPlexAccount

from scanner import MOVIE, SHOW
from settings import library_pairs

COMPARABLE_TYPES = (SHOW, MOVIE)


def get_plex():
    token = os.getenv("PLEX_TOKEN")
    server_name = os.getenv("PLEX_SERVER_NAME")
    if not token or not server_name:
        raise RuntimeError("PLEX_TOKEN and PLEX_SERVER_NAME must be set (see .env.example).")
    account = MyPlexAccount(token=token)
    return account.resource(server_name).connect()


def get_library_sections(plex, pair):
    low_section = plex.library.section(pair.low)
    high_section = plex.library.section(pair.high)
    if low_section.type != high_section.type:
        raise RuntimeError(f"{pair.low} and {pair.high} hold different things ({low_section.type} and {high_section.type}); compare two libraries of the same kind.")
    if low_section.type not in COMPARABLE_TYPES:
        raise RuntimeError(f"{pair.low} is a {low_section.type} library; only TV and movie libraries can be compared.")
    return low_section, high_section


if __name__ == "__main__":
    from dotenv import load_dotenv

    BASE_DIR = os.path.dirname(os.path.abspath(__file__))
    load_dotenv(os.path.join(BASE_DIR, ".env"))

    plex = get_plex()
    print(f"Connected to Plex server: {plex.friendlyName}")

    for pair in library_pairs():
        low_section, high_section = get_library_sections(plex, pair)
        print(f"Low library:  {low_section.title}")
        print(f"High library: {high_section.title}")
