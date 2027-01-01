"""Browse an artist's albums and play them or append them to the playlist on the active Spotify device."""

from pathlib import Path

import voluptuous as vol

from homeassistant.components import websocket_api
from homeassistant.components.frontend import add_extra_js_url
from homeassistant.components.http import StaticPathConfig
from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv

from .const import CARD_URL, CONF_PLAYER, DOMAIN, SPOTIFYPLUS, VERSION

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config) -> bool:
    """Serve the card and register the commands it uses."""
    card = Path(__file__).parent / "frontend" / "card.js"
    await hass.http.async_register_static_paths([StaticPathConfig(CARD_URL, str(card), False)])
    add_extra_js_url(hass, f"{CARD_URL}?v={VERSION}")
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
    async def job():
        context = connection.context(msg)
        name = msg["artist"].strip()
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
