"""Run against a real Home Assistant core with a fake SpotifyPlus."""

import time
from unittest.mock import patch

from homeassistant.core import SupportsResponse
from homeassistant.exceptions import HomeAssistantError
from homeassistant.setup import async_setup_component

DOMAIN = "spotify_albums"


async def test_flow_and_commands(hass, hass_ws_client, enable_custom_integrations):
    calls = []

    def fake(name, items):
        async def handler(call):
            calls.append((name, dict(call.data)))
            return {"result": {"items": items}} if call.return_response else None

        hass.services.async_register(
            "spotifyplus", name, handler, supports_response=SupportsResponse.OPTIONAL
        )

    fake("search_artists", [{"id": "1", "name": "Abba"}])
    fake("get_artist_albums", [{"name": "Arrival", "uri": "spotify:album:9", "image_url": None}])
    fake("get_album_tracks", [{"uri": "spotify:track:a"}, {"uri": "spotify:track:b"}])
    fake("player_media_play_context", [])
    fake("playlist_items_add", [])
    playing = {"type": "playlist", "uri": "spotify:playlist:PL"}

    async def state(call):
        return {"result": {"context": playing}}

    hass.services.async_register(
        "spotifyplus", "get_player_playback_state", state,
        supports_response=SupportsResponse.OPTIONAL,
    )
    assert await async_setup_component(hass, "http", {})
    from custom_components.spotify_albums import AlbumCache
    CACHE_SECONDS = 7 * 86400

    flow = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    assert flow["type"] == "form"
    done = await hass.config_entries.flow.async_configure(
        flow["flow_id"], {"player": "media_player.spotifyplus_a"}
    )
    assert done["type"] == "create_entry"
    await hass.async_block_till_done()
    ws = await hass_ws_client(hass)

    async def send(**msg):
        await ws.send_json_auto_id(msg)
        reply = await ws.receive_json()
        assert reply["success"], reply
        return reply["result"]

    result = await send(type=f"{DOMAIN}/search", artist="abba")
    assert result["albums"][0]["uri"] == "spotify:album:9"
    assert calls[-1][1]["limit_total"] == 9999
    before = len(calls)
    assert await send(type=f"{DOMAIN}/search", artist=" ABBA ") == result
    assert len(calls) == before  # served from the cache

    # still cached after a restart, gone once expired
    hass.data[DOMAIN] = AlbumCache(hass)
    await send(type=f"{DOMAIN}/search", artist="abba")
    assert len(calls) == before
    with patch("time.time", return_value=time.time() + CACHE_SECONDS + 1):
        await send(type=f"{DOMAIN}/search", artist="abba")
    assert len(calls) == before + 2

    attempts = []

    async def limited(call):
        attempts.append(1)
        raise HomeAssistantError("Too many requests QUOTA_EXCEEDED (retry-after: 600 seconds)")

    hass.services.async_register(
        "spotifyplus", "search_artists", limited, supports_response=SupportsResponse.OPTIONAL
    )

    async def refused(artist):
        await ws.send_json_auto_id({"type": f"{DOMAIN}/search", "artist": artist})
        reply = await ws.receive_json()
        assert not reply["success"]
        assert "Try again after" in reply["error"]["message"]

    await refused("Queen")
    await refused("Kiss")
    hass.data[DOMAIN] = AlbumCache(hass)  # restart
    await refused("Queen")
    assert len(attempts) == 1
    await send(type=f"{DOMAIN}/search", artist="abba")  # cache still works

    # Now only the album list is blocked: fall back to search.
    hass.data[DOMAIN] = AlbumCache(hass)
    await hass.data[DOMAIN]._lockout.async_remove()
    fake("search_artists", [{"id": "2", "name": "Queen"}])
    hit = {"album_type": "album", "artists": [{"id": "2"}], "image_url": None}
    fake(
        "search_albums",
        [
            {**hit, "name": "Jazz", "uri": "spotify:album:j"},
            {**hit, "name": "Single", "uri": "spotify:album:s", "album_type": "single"},
            {**hit, "name": "Other", "uri": "spotify:album:o", "artists": [{"id": "3"}]},
        ],
    )

    async def albums_limited(call):
        attempts.append(1)
        raise HomeAssistantError("Too many requests (retry-after: 600 seconds)")

    hass.services.async_register(
        "spotifyplus", "get_artist_albums", albums_limited,
        supports_response=SupportsResponse.OPTIONAL,
    )
    attempts.clear()
    partial = await send(type=f"{DOMAIN}/search", artist="Queen")
    assert partial["partial"] and [a["name"] for a in partial["albums"]] == ["Jazz"]
    before = len(calls)
    assert await send(type=f"{DOMAIN}/search", artist="queen") == partial
    assert len(calls) == before

    # after the lockout the full list replaces the stopgap
    fake("get_artist_albums", [{"name": "Innuendo", "uri": "spotify:album:i"}])
    with patch("time.time", return_value=time.time() + 601):
        full = await send(type=f"{DOMAIN}/search", artist="Queen")
    assert not full["partial"] and full["albums"][0]["name"] == "Innuendo"
    assert len(attempts) == 1

    await send(type=f"{DOMAIN}/play", uri="spotify:album:9")
    assert "device_id" not in calls[-1][1]
    await send(type=f"{DOMAIN}/append", uri="spotify:album:9")
    assert calls[-1][1]["uris"] == "spotify:track:a,spotify:track:b"
    assert calls[-1][1]["playlist_id"] == "PL"
    assert "position" not in calls[-1][1]

    playing.clear()
    before = len(calls)
    await ws.send_json_auto_id({"type": f"{DOMAIN}/append", "uri": "spotify:album:9"})
    assert not (await ws.receive_json())["success"]
    assert len(calls) == before

    entry = hass.config_entries.async_entries(DOMAIN)[0]
    options = await hass.config_entries.options.async_init(entry.entry_id)
    await hass.config_entries.options.async_configure(
        options["flow_id"], {"player": "media_player.spotifyplus_b", "album_cache_days": 7, "podcast_cache_minutes": 30}
    )
    await send(type=f"{DOMAIN}/play", uri="spotify:album:9")
    assert calls[-1][1]["entity_id"] == "media_player.spotifyplus_b"
