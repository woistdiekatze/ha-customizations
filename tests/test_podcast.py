from homeassistant.core import SupportsResponse
from homeassistant.setup import async_setup_component

DOMAIN = "spotify_albums"


def episode(n, done=False, at=0, **extra):
    return {
        "name": f"Folge {n}",
        "uri": f"spotify:episode:{n}",
        "release_date": "2026-01-01",
        "resume_point": {"fully_played": done, "resume_position_ms": at},
        **extra,
    }


async def test_podcast(hass, hass_ws_client, enable_custom_integrations):
    calls = []
    # newest first, as Spotify returns them
    feed = [
        episode(6),
        episode(5, is_playable=False, restrictions={"reason": "payment_required"}),
        episode(4, name="PRO Folge 4"),
        episode(3, at=120000),
        episode(2, done=True),
        episode(1),
    ]

    def fake(service, items):
        async def handler(call):
            calls.append((service, dict(call.data)))
            return {"result": {"items": items}} if call.return_response else None

        hass.services.async_register(
            "spotifyplus", service, handler, supports_response=SupportsResponse.OPTIONAL
        )

    fake("search_shows", [{"id": "s", "name": "Show"}])
    fake("get_show_episodes", feed)
    fake("player_media_play_tracks", [])
    assert await async_setup_component(hass, "http", {})
    flow = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    await hass.config_entries.flow.async_configure(
        flow["flow_id"], {"player": "media_player.spotifyplus_a"}
    )
    await hass.async_block_till_done()
    ws = await hass_ws_client(hass)

    async def send(**msg):
        await ws.send_json_auto_id(msg)
        reply = await ws.receive_json()
        assert reply["success"], reply
        return reply["result"]

    result = await send(type=f"{DOMAIN}/podcast", podcast="show", skip="pro ")
    assert [e["name"] for e in result["episodes"]] == ["Folge 3", "Folge 6"]
    assert result["position_ms"] == 120000

    before = len(calls)
    await send(type=f"{DOMAIN}/podcast", podcast="show", skip="pro ")
    assert len(calls) == before  # from memory
    await send(type=f"{DOMAIN}/podcast", podcast="show", skip="pro ", fresh=True)
    assert len(calls) == before + 1

    await send(type=f"{DOMAIN}/podcast_play", podcast="show", skip="pro ")
    assert calls[-1][1]["uris"] == "spotify:episode:3,spotify:episode:6"
    assert calls[-1][1]["position_ms"] == 120000
    assert [c[0] for c in calls].count("search_shows") == 1  # show id is cached

    # finished marker: start with the next one, from the beginning
    feed[3] = episode(3, done=True)
    result = await send(type=f"{DOMAIN}/podcast", podcast="show", skip="pro ")
    assert [e["name"] for e in result["episodes"]] == ["Folge 6"]
    assert result["position_ms"] == 0

    # cache time 0 switches it off
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    options = await hass.config_entries.options.async_init(entry.entry_id)
    done = await hass.config_entries.options.async_configure(
        options["flow_id"],
        {"player": "media_player.spotifyplus_a", "album_cache_days": 30, "podcast_cache_minutes": 0},
    )
    assert done["data"]["album_cache_days"] == 30
    before = len(calls)
    await send(type=f"{DOMAIN}/podcast", podcast="show", skip="pro ")
    assert len(calls) == before + 1
