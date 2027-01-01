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

from .const import CACHE_SECONDS, CARD_URL, CONF_PLAYER, DOMAIN, SPOTIFYPLUS, VERSION

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)
# SpotifyPlus: "... (retry-after: 66000 seconds)"
RETRY_AFTER = re.compile(r"retry\D{0,12}?(\d+)\s*sec", re.IGNORECASE)


def _locked_out(until: float) -> HomeAssistantError:
    when = dt_util.as_local(dt_util.utc_from_timestamp(until))
    return HomeAssistantError(
        f"Spotify quota exceeded. Try again after {when:%d.%m. %H:%M}."
    )


class AlbumCache:
    """Keep search results on disk, so a dashboard view costs no Spotify quota."""

    def __init__(self, hass: HomeAssistant) -> None:
        self._store = Store(hass, 1, f"{DOMAIN}.albums")
        self._data: dict | None = None
        self._lockout = Store(hass, 1, f"{DOMAIN}.lockout")
        self._until: float | None = None
        # Two cards asking at once must not both go to Spotify.
        self._lock = asyncio.Lock()

    async def get(self, key: str, fetch) -> dict:
        async with self._lock:
            if self._data is None:
                self._data = await self._store.async_load() or {}
            now = time.time()
            hit = self._data.get(key)
            if hit and now - hit["time"] < CACHE_SECONDS:
                return hit["result"]
            if self._until is None:
                self._until = (await self._lockout.async_load() or {}).get("until", 0)
            if now < self._until:
                raise _locked_out(self._until)
            try:
                result = await fetch()
            except Exception as err:
                if not (match := RETRY_AFTER.search(str(err))):
                    raise
                # Remember it, so no card asks again before Spotify allows it.
                self._until = now + int(match[1])
                await self._lockout.async_save({"until": self._until})
                raise _locked_out(self._until) from err
            if result["albums"]:
                self._data = {
                    k: v for k, v in self._data.items() if now - v["time"] < CACHE_SECONDS
                }
                self._data[key] = {"time": now, "result": result}
                await self._store.async_save(self._data)
            return result


async def async_setup(hass: HomeAssistant, config) -> bool:
    """Serve the card and register the commands it uses."""
    card = Path(__file__).parent / "frontend" / "card.js"
    await hass.http.async_register_static_paths([StaticPathConfig(CARD_URL, str(card), False)])
    add_extra_js_url(hass, f"{CARD_URL}?v={VERSION}")
    hass.data[DOMAIN] = AlbumCache(hass)
    for command in (ws_search, ws_play, ws_append):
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
        context = connection.context(msg)
        found = await _call(hass, context, "search_artists", criteria=name, limit=5)
        artists = found["result"]["items"]
        if not artists:
            return {"artist": None, "albums": []}
        artist = next(
            (a for a in artists if a["name"].casefold() == name.casefold()), artists[0]
        )
        albums = await _call(
            hass,
            context,
            "get_artist_albums",
            artist_id=artist["id"],
            include_groups="album",
            limit_total=9999,  # SpotifyPlus pages through all results
            sort_result=True,
        )
        return {
            "artist": artist["name"],
            "albums": [
                {"name": a["name"], "uri": a["uri"], "image": a.get("image_url")}
                for a in albums["result"]["items"]
            ],
        }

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
