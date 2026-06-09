"""Search Ultimate Guitar for chord charts matching a song."""

from __future__ import annotations

import hashlib
import re
import secrets
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlencode

import aiohttp

UG_API = "https://api.ultimate-guitar.com/api/v1"
UG_USER_AGENT = "UGT_ANDROID/4.11.1 (Pixel; 8.1.0)"
CHORDS_TYPE = 300
MIN_MATCH_SCORE = 60
MAX_TAB_ATTEMPTS = 5


def _normalize(text: str | None) -> str:
    if not text:
        return ""
    text = text.lower()
    text = re.sub(r"[^\w\s]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _slug(text: str) -> str:
    text = _normalize(text)
    return re.sub(r"[\s_]+", "-", text)


def _score_tab(tab: dict[str, Any], *, title: str, artist: str) -> float:
    tab_title = _normalize(tab.get("song_name"))
    tab_artist = _normalize(str(tab.get("artist_name", "")))
    wanted_title = _normalize(title)
    wanted_artist = _normalize(artist)

    score = 0.0
    if tab_title == wanted_title:
        score += 100
    elif wanted_title and wanted_title in tab_title:
        score += 60

    if tab_artist == wanted_artist:
        score += 100
    elif wanted_artist and wanted_artist in tab_artist:
        score += 50
    elif wanted_artist and tab_artist in wanted_artist:
        score += 40

    score += float(tab.get("rating") or 0) * 10
    score += min(float(tab.get("votes") or 0) / 1000, 20)
    return score


def _ug_headers() -> dict[str, str]:
    device_id = secrets.token_hex(8)
    now = datetime.now(timezone.utc)
    payload = f"{device_id}{now.strftime('%Y-%m-%d')}:{now.hour}createLog()"
    return {
        "Accept": "application/json",
        "User-Agent": UG_USER_AGENT,
        "X-UG-CLIENT-ID": device_id,
        "X-UG-API-KEY": hashlib.md5(payload.encode()).hexdigest(),
    }


def _build_tab_url(tab: dict[str, Any]) -> str:
    artist = _slug(str(tab.get("artist_name", "unknown")))
    song = _slug(str(tab.get("song_name", "unknown")))
    tab_id = tab["id"]
    return f"https://tabs.ultimate-guitar.com/tab/{artist}/{song}-chords-{tab_id}"


def _search_url(title: str, artist: str | None) -> str:
    query = f"{title} {artist}".strip() if artist else title
    return (
        "https://www.ultimate-guitar.com/search.php?"
        + urlencode({"search_type": "title", "value": query})
    )


def _result_from_tab(
    tab: dict[str, Any],
    *,
    url: str,
    tab_info: dict[str, Any] | None = None,
) -> dict[str, Any]:
    info = tab_info or {}
    return {
        "chord_url": url,
        "chord_source": "Ultimate Guitar",
        "chord_song": info.get("song_name") or tab.get("song_name"),
        "chord_artist": info.get("artist_name") or tab.get("artist_name"),
        "chord_rating": info.get("rating") or tab.get("rating"),
        "chord_votes": info.get("votes") or tab.get("votes"),
        "chord_key": info.get("tonality_name") or tab.get("tonality_name"),
    }


async def _ug_get_json(
    session: aiohttp.ClientSession,
    path: str,
    params: dict[str, Any],
) -> dict[str, Any] | None:
    url = f"{UG_API}{path}?{urlencode(params)}"
    try:
        async with session.get(url, headers=_ug_headers()) as resp:
            if resp.status >= 400:
                return None
            return await resp.json()
    except aiohttp.ClientError:
        return None


async def _fetch_tab_url(
    session: aiohttp.ClientSession,
    tab: dict[str, Any],
) -> tuple[str, dict[str, Any] | None]:
    tab_info = await _ug_get_json(
        session,
        "/tab/info",
        {"tab_id": tab["id"], "tab_access_type": "public"},
    )
    if tab_info and tab_info.get("urlWeb"):
        return tab_info["urlWeb"], tab_info
    return _build_tab_url(tab), tab_info


async def find_chord_link(
    title: str,
    artist: str | None = None,
    *,
    session: aiohttp.ClientSession | None = None,
) -> dict[str, Any] | None:
    """Find the best-matching guitar chord chart on Ultimate Guitar."""
    query = title if not artist else f"{title} {artist}"
    owns_session = session is None
    if owns_session:
        session = aiohttp.ClientSession()

    try:
        data = await _ug_get_json(
            session,
            "/tab/search",
            {"title": query, "type": CHORDS_TYPE, "page": 1},
        )
        if not data:
            return None

        tabs = [tab for tab in data.get("tabs", []) if tab.get("type") == "Chords"]
        if not tabs:
            return None

        ranked = sorted(
            tabs,
            key=lambda tab: _score_tab(tab, title=title, artist=artist or ""),
            reverse=True,
        )
        if _score_tab(ranked[0], title=title, artist=artist or "") < MIN_MATCH_SCORE:
            return None

        for tab in ranked[:MAX_TAB_ATTEMPTS]:
            url, tab_info = await _fetch_tab_url(session, tab)
            if url:
                return _result_from_tab(tab, url=url, tab_info=tab_info)

        return {
            "chord_url": _search_url(title, artist),
            "chord_source": "Ultimate Guitar (search)",
            "chord_song": title,
            "chord_artist": artist,
        }
    finally:
        if owns_session and session is not None:
            await session.close()
