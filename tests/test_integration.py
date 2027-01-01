"""Run against a real Home Assistant core with a fake SpotifyPlus."""

from homeassistant.core import SupportsResponse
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
        options["flow_id"], {"player": "media_player.spotifyplus_b"}
    )
    await send(type=f"{DOMAIN}/play", uri="spotify:album:9")
    assert calls[-1][1]["entity_id"] == "media_player.spotifyplus_b"
