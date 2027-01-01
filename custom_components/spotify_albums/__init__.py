"""Browse an artist's albums and play them or append them to the playlist on the active Spotify device."""

import asyncio
from pathlib import Path
import re
import time

import voluptuous as vol

from homeassistant.components import websocket_api
from homeassistant.components.frontend import add_extra_js_url
from homeassistant.components.http import StaticPathConfig
from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import (
    CARD_URL,
    CONF_ALBUM_DAYS,
    CONF_FINISHED_DAYS,
    CONF_PLAYER,
    CONF_PODCAST_MINUTES,
    DEFAULT_ALBUM_DAYS,
    DEFAULT_FINISHED_DAYS,
    DEFAULT_PODCAST_MINUTES,
    DOMAIN,
    SEARCH_FALLBACK_LIMIT,
    SPOTIFYPLUS,
    VERSION,
)
from .podcast import MAX_PAGES, MAX_QUEUE, PAGE, done_block, listed_oldest_first, plan

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)
# SpotifyPlus: "... (retry-after: 66000 seconds)"
RETRY_AFTER = re.compile(r"retry\D{0,12}?(\d+)\s*sec", re.IGNORECASE)


class LockedOut(HomeAssistantError):
    """Spotify refuses this kind of request until a given time."""

    def __init__(self, until: float) -> None:
        when = dt_util.as_local(dt_util.utc_from_timestamp(until))
        super().__init__(f"Spotify quota exceeded. Try again after {when:%d.%m. %H:%M}.")
        self.until = until


def _option(hass: HomeAssistant, key: str, default: int) -> int:
    for entry in hass.config_entries.async_entries(DOMAIN):
        return entry.options.get(key, default)
    return default


def _expires(entry: dict, lifetime: float) -> float:
    # "until" marks a stopgap; 0.5.x and 0.6.x only stored "expires"
    if "until" in entry:
        return entry["until"]
    if "time" in entry:
        return entry["time"] + lifetime
    return entry.get("expires", 0)


class AlbumCache:
    """Keep results on disk and remember lockouts, to save Spotify quota."""

    def __init__(self, hass: HomeAssistant) -> None:
        self._store = Store(hass, 1, f"{DOMAIN}.albums")
        self._data: dict | None = None
        self._lockout = Store(hass, 1, f"{DOMAIN}.lockout")
        self._until: dict | None = None
        self._hass = hass
        self.podcasts: dict = {}  # in memory only: listening positions age fast
        # where each show's finished block ends, counted from the oldest episode
        self.markers = Store(hass, 1, f"{DOMAIN}.finished")
        # Two cards asking at once must not both go to Spotify.
        self._lock = asyncio.Lock()

    async def ask(self, bucket: str, request):
        """Run a request unless Spotify has locked its quota bucket."""
        if self._until is None:
            self._until = await self._lockout.async_load() or {}
        if time.time() < self._until.get(bucket, 0):
            raise LockedOut(self._until[bucket])
        try:
            return await request()
        except Exception as err:
            if not (match := RETRY_AFTER.search(str(err))):
                raise
            self._until[bucket] = time.time() + int(match[1])
            await self._lockout.async_save(self._until)
            raise LockedOut(self._until[bucket]) from err

    def _lifetime(self) -> float:
        return _option(self._hass, CONF_ALBUM_DAYS, DEFAULT_ALBUM_DAYS) * 86400

    async def show(self, key: str, fetch) -> dict | None:
        """Remember which show a name stands for. Episodes are never cached."""
        async with self._lock:
            if self._data is None:
                self._data = await self._store.async_load() or {}
            hit = self._data.get(key)
            if hit and time.time() < _expires(hit, self._lifetime()):
                return hit["result"]
            result = await fetch()
            if result:
                self._data[key] = {"time": time.time(), "result": result}
                await self._store.async_save(self._data)
            return result

    async def get(self, key: str, fetch) -> dict:
        async with self._lock:
            if self._data is None:
                self._data = await self._store.async_load() or {}
            now = time.time()
            hit = self._data.get(key)
            lifetime = self._lifetime()
            if hit and now < _expires(hit, lifetime):
                return hit["result"]
            result, expires = await fetch()
            if result["albums"] or result.get("partial"):
                self._data = {
                    k: v for k, v in self._data.items() if now < _expires(v, lifetime)
                }
                self._data[key] = {"time": now, "result": result}
                if expires:
                    self._data[key]["until"] = expires
                await self._store.async_save(self._data)
            return result


async def async_setup(hass: HomeAssistant, config) -> bool:
    """Serve the card and register the commands it uses."""
    card = Path(__file__).parent / "frontend" / "card.js"
    await hass.http.async_register_static_paths([StaticPathConfig(CARD_URL, str(card), False)])
    add_extra_js_url(hass, f"{CARD_URL}?v={VERSION}")
    podcast = Path(__file__).parent / "frontend" / "podcast.js"
    url = f"/{DOMAIN}/podcast.js"
    await hass.http.async_register_static_paths([StaticPathConfig(url, str(podcast), False)])
    add_extra_js_url(hass, f"{url}?v={VERSION}")
    hass.data[DOMAIN] = AlbumCache(hass)
    for command in (ws_search, ws_play, ws_append, ws_podcast, ws_podcast_play):
        websocket_api.async_register_command(hass, command)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    return True


def _player(hass: HomeAssistant) -> str:
    for entry in hass.config_entries.async_entries(DOMAIN):
        if entry.state is ConfigEntryState.LOADED:
            return entry.options.get(CONF_PLAYER, entry.data[CONF_PLAYER])
    raise HomeAssistantError("Spotify Albums is not set up")


async def _call(hass, context, service: str, response: bool = True, **data):
    return await hass.services.async_call(
        SPOTIFYPLUS,
        service,
        {"entity_id": _player(hass), **data},
        blocking=True,
        context=context,
        return_response=response,
    )


async def _reply(connection, msg, job) -> None:
    try:
        connection.send_result(msg["id"], await job)
    except Exception as err:  # show SpotifyPlus errors in the card
        connection.send_error(msg["id"], "spotify_error", str(err))


@websocket_api.websocket_command(
    {vol.Required("type"): f"{DOMAIN}/search", vol.Required("artist"): str}
)
@websocket_api.async_response
async def ws_search(hass, connection, msg):
    name = msg["artist"].strip()

    async def fetch():
        """Return the result and, if it is only a stopgap, when it expires."""
        context = connection.context(msg)
        cache = hass.data[DOMAIN]
        found = await cache.ask(
            "search",
            lambda: _call(hass, context, "search_artists", criteria=name, limit=5),
        )
        artists = found["result"]["items"]
        if not artists:
            return {"artist": None, "albums": []}, None
        artist = next(
            (a for a in artists if a["name"].casefold() == name.casefold()), artists[0]
        )
        expires = None
        try:
            response = await cache.ask(
                "albums",
                lambda: _call(
                    hass,
                    context,
                    "get_artist_albums",
                    artist_id=artist["id"],
                    include_groups="album",
                    limit_total=9999,  # SpotifyPlus pages through all results
                    sort_result=True,
                ),
            )
            albums = response["result"]["items"]
        except LockedOut as locked:
            # The album list is blocked; search has its own quota.
            expires = locked.until
            query = artist["name"].replace('"', "")
            response = await cache.ask(
                "search",
                lambda: _call(
                    hass,
                    context,
                    "search_albums",
                    criteria=f'artist:"{query}"',
                    limit_total=SEARCH_FALLBACK_LIMIT,
                ),
            )
            albums = sorted(
                (
                    a
                    for a in response["result"]["items"]
                    if a.get("album_type") == "album"
                    and any(x["id"] == artist["id"] for x in a.get("artists", []))
                ),
                key=lambda a: a["name"].casefold(),
            )
        return {
            "artist": artist["name"],
            "partial": expires is not None,
            "albums": [
                {"name": a["name"], "uri": a["uri"], "image": a.get("image_url")}
                for a in albums
            ],
        }, expires

    async def job():
        # _player() fails here if the integration is not set up, cached or not.
        key = f"{_player(hass)}|{name.casefold()}"
        return await hass.data[DOMAIN].get(key, fetch)

    await _reply(connection, msg, job())


@websocket_api.websocket_command(
    {vol.Required("type"): f"{DOMAIN}/play", vol.Required("uri"): str}
)
@websocket_api.async_response
async def ws_play(hass, connection, msg):
    # No device_id: playback stays on the device that is active now.
    await _reply(
        connection,
        msg,
        _call(
            hass,
            connection.context(msg),
            "player_media_play_context",
            response=False,
            context_uri=msg["uri"],
        ),
    )


@websocket_api.websocket_command(
    {vol.Required("type"): f"{DOMAIN}/append", vol.Required("uri"): str}
)
@websocket_api.async_response
async def ws_append(hass, connection, msg):
    async def job():
        context = connection.context(msg)
        state = await _call(hass, context, "get_player_playback_state")
        playing = state["result"].get("context") or {}
        if playing.get("type") != "playlist":
            raise HomeAssistantError("Spotify is not playing a playlist right now")
        tracks = await _call(
            hass,
            context,
            "get_album_tracks",
            album_id=msg["uri"].split(":")[-1],
            limit_total=9999,
        )
        uris = [t["uri"] for t in tracks["result"]["items"]]
        # Spotify accepts at most 100 items per request. No position means "at the end".
        for start in range(0, len(uris), 100):
            await _call(
                hass,
                context,
                "playlist_items_add",
                response=False,
                playlist_id=playing["uri"].split(":")[-1],
                uris=",".join(uris[start : start + 100]),
            )

    await _reply(connection, msg, job())


async def _next_episodes(hass, context, msg: dict, fresh: bool):
    """Plan what to play, from memory unless it is too old or `fresh` is asked."""
    podcasts = hass.data[DOMAIN].podcasts
    name, skip = msg["podcast"].strip(), msg["skip"]
    key = (_player(hass), name.casefold(), skip, msg["skip_finished"])
    minutes = _option(hass, CONF_PODCAST_MINUTES, DEFAULT_PODCAST_MINUTES)
    hit = podcasts.get(key)
    if not fresh and hit and time.time() - hit[0] < minutes * 60:
        return hit[1]
    result = await _read_episodes(hass, context, name, skip, msg["skip_finished"])
    podcasts[key] = (time.time(), result)
    return result


async def _read_episodes(hass, context, name: str, skip: str, skip_finished: bool):
    """Find the show, read its episodes from the oldest end, and plan what to play."""
    cache = hass.data[DOMAIN]

    async def find_show():
        found = await cache.ask(
            "search",
            lambda: _call(hass, context, "search_shows", criteria=name, limit=5),
        )
        shows = found["result"]["items"]
        if not shows:
            return None
        show = next(
            (s for s in shows if s["name"].casefold() == name.casefold()), shows[0]
        )
        return {"id": show["id"], "name": show["name"]}

    show = await cache.show(f"{_player(hass)}|show|{name.casefold()}", find_show)
    if not show:
        return None, [], 0

    async def fetch_page(offset: int, limit: int) -> dict:
        response = await cache.ask(
            "episodes",
            lambda: _call(
                hass,
                context,
                "get_show_episodes",
                show_id=show["id"],
                limit=limit,
                offset=offset,
            ),
        )
        return response["result"]

    words = [w.strip().casefold() for w in skip.split(",") if w.strip()]
    # The first page tells how many there are and in which direction they run.
    first = await fetch_page(0, PAGE)
    total = first.get("total") or len(first["items"])
    ascending = listed_oldest_first(first["items"])

    async def read(start: int, limit: int) -> list[dict]:
        """Read a slice counted from the newest episode, returned newest first."""
        offset = max(0, total - start - limit) if ascending else start
        if offset == 0 and limit <= len(first["items"]):
            items = first["items"][:limit]
        else:
            items = (await fetch_page(offset, limit))["items"]
        return items[::-1] if ascending else items

    # Skip the finished block found last time. Counting from the oldest episode
    # stays valid when new ones are published.
    markers = await cache.markers.async_load() or {}
    key = f"{_player(hass)}|{show['id']}|{skip.casefold()}"
    days = _option(hass, CONF_FINISHED_DAYS, DEFAULT_FINISHED_DAYS)
    mark = markers.get(key)
    if mark and (time.time() - mark["time"] >= days * 86400 or mark["done"] > total):
        mark = None
    # Read its last episode again, to notice if the feed or its state changed.
    end = total - mark["done"] + 1 if mark else total
    episodes: list[dict] = []
    queue, position = [], 0
    for _ in range(MAX_PAGES):
        start = max(0, end - PAGE)
        chunk = await read(start, end - start)
        if mark and not episodes:
            anchor = chunk[-1] if chunk else {}
            if anchor.get("uri") != mark["uri"] or done_block([anchor], words) != 1:
                mark, end = None, total  # start over from the oldest episode
                continue
        episodes = chunk + episodes
        end = start
        queue, position = plan(episodes, words, skip_finished)
        if not end or len(queue) >= MAX_QUEUE:
            oldest_first = episodes[::-1]
            block = done_block(oldest_first, words)
            if block and days:
                markers[key] = {
                    "done": block + (mark["done"] - 1 if mark else 0),
                    "uri": oldest_first[block - 1]["uri"],
                    # time of the last full read, so it is repeated now and then
                    "time": mark["time"] if mark else time.time(),
                }
                await cache.markers.async_save(markers)
            return show["name"], queue, position
    raise HomeAssistantError("This podcast has too many episodes to read")


PODCAST_FIELDS = {
    vol.Required("podcast"): str,
    vol.Optional("skip", default=""): str,
    vol.Optional("skip_finished", default=False): bool,
}


@websocket_api.websocket_command(
    {vol.Required("type"): f"{DOMAIN}/podcast", **PODCAST_FIELDS, vol.Optional("fresh", default=False): bool}
)
@websocket_api.async_response
async def ws_podcast(hass, connection, msg):
    async def job():
        show, queue, position = await _next_episodes(
            hass, connection.context(msg), msg, msg["fresh"]
        )
        return {
            "show": show,
            "position_ms": position,
            "episodes": [
                {"name": e["name"], "date": e.get("release_date")} for e in queue
            ],
        }

    await _reply(connection, msg, job())


@websocket_api.websocket_command(
    {vol.Required("type"): f"{DOMAIN}/podcast_play", **PODCAST_FIELDS}
)
@websocket_api.async_response
async def ws_podcast_play(hass, connection, msg):
    async def job():
        context = connection.context(msg)
        # Always read again, so the resume position is current.
        show, queue, position = await _next_episodes(
            hass, context, msg, True
        )
        if not queue:
            raise HomeAssistantError("No unplayed episode found")
        await _call(
            hass,
            context,
            "player_media_play_tracks",
            response=False,
            uris=",".join(e["uri"] for e in queue),
            position_ms=position,
            shuffle=False,
        )
        # What was just read is outdated as soon as it plays.
        hass.data[DOMAIN].podcasts.clear()
        return {"show": show, "count": len(queue)}

    await _reply(connection, msg, job())
