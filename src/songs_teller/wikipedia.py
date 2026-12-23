"""Retrieve bounded music context from an identified Wikipedia article."""

import re
from typing import Dict, Optional, Tuple

import requests

from songs_teller import __version__
from songs_teller.text_prep import clean_track_field

API_URL = "https://en.wikipedia.org/w/api.php"
USER_AGENT = f"SongsTeller/{__version__} (https://github.com/Fjordo/songs-teller)"

TRACK_ROLES = re.compile(r"\b(song|single|concerto|sonata|symphony|composition|piece)\b", re.I)
ARTIST_ROLES = re.compile(
    r"\b(band|musical group|duo|singer|rapper|musician|composer|violinist|"
    r"cellist|pianist|guitarist|conductor|drummer|bassist|vocalist|orchestra)\b", re.I
)


def _key(text: str) -> str:
    return " ".join(text.replace("’", "'").replace("_", " ").casefold().split())


def _articles(**params) -> Dict:
    response = requests.get(
        API_URL,
        params={
            "action": "query", "format": "json", "formatversion": 2,
            "prop": "extracts|pageprops|info", "explaintext": 1, "exchars": 1200,
            "ppprop": "disambiguation", **params,
        },
        headers={"User-Agent": USER_AGENT},
        timeout=(2, 2),
    )
    response.raise_for_status()
    return response.json()["query"]


def _excerpt(text: str) -> str:
    # TextExtracts may truncate with an ellipsis. Keep complete source sentences.
    text = re.split(r"(?im)^=+\s*(charts?|references|external links|track listing)\b", text)[0]
    text = re.sub(r"(?m)^=+[^\n]*=+\s*$", "", text).strip()
    text = re.sub(r"(?:\.\.\.|…)$", "", text)
    ends = list(re.finditer(r"(?<!\bNo)(?<!\bOp)[.!?][\"”']?(?=\s|$)", text))
    return " ".join(text[: ends[-1].end()].split()) if ends else ""


def lookup(artist: str, title: str) -> Optional[Tuple[int, int, str, str]]:
    """Return page ID, revision, scope and excerpt, or no unambiguous match."""
    artist = clean_track_field(artist).strip()
    title = clean_track_field(title).strip()
    if not artist or not title or any(char in artist + title for char in "|#<>[]{}\n\r"):
        return None

    track_titles = {title, f"{title} (song)", f"{title} ({artist} song)", f"{title} (composition)"}
    artist_titles = {artist, f"{artist} (band)", f"{artist} (musician)", f"{artist} (singer)"}
    result = _articles(titles="|".join(sorted(track_titles | artist_titles)), redirects=1, exintro=1)
    redirects = {_key(row["from"]): _key(row["to"]) for row in result.get("redirects", [])}
    track_keys = {redirects.get(_key(name), _key(name)) for name in track_titles}
    artist_keys = {_key(name) for name in artist_titles}
    artist_name = re.compile(rf"(?<!\w){re.escape(_key(artist))}(?!\w)")
    tracks = []
    artists = []
    for page in result["pages"]:
        excerpt = page.get("extract", "").strip()
        if not excerpt or "disambiguation" in page.get("pageprops", {}):
            continue
        name = _key(page["title"])
        # Credits near the article opening establish identity. Mentions later in
        # the page could be about a cover or a different artist with the same title.
        opening = re.split(r'(?<=[.!?])\s+(?=[A-Z"“])', excerpt, maxsplit=1)[0]
        lead = _key(opening)[:360]
        if name in track_keys and TRACK_ROLES.search(lead) and artist_name.search(lead):
            tracks.append(page)
        elif name in artist_keys and ARTIST_ROLES.search(lead[:230]):
            artists.append(page)

    if len(tracks) == 1:
        page = tracks[0]
        # The lead identifies the song. The article body may explain how it was made.
        article = _articles(pageids=page["pageid"], exsectionformat="wiki")["pages"][0]
        text = _excerpt(page["extract"])
        if article.get("lastrevid") == page["lastrevid"]:
            text = _excerpt(article.get("extract", "")) or text
        if text:
            return page["pageid"], page["lastrevid"], "work", text

    if len(artists) == 1:
        page = artists[0]
        text = _excerpt(page["extract"])
        if text:
            return page["pageid"], page["lastrevid"], "artist", text
    return None
