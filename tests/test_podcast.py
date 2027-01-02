from datetime import date, timedelta

from homeassistant.core import SupportsResponse
from homeassistant.setup import async_setup_component

DOMAIN = "spotify_albums"


def episode(n, done=False, at=0, **extra):
    return {
        "name": f"Folge {n}",
        "uri": f"spotify:episode:{n}",
        "release_date": str(date(2026, 1, 1) + timedelta(days=n)),
        "resume_point": {"fully_played": done, "resume_position_ms": at},
        **extra,
    }


async def test_podcast(hass, hass_ws_client, enable_custom_integrations):
    calls = []
    # newest first, as Spotify returns them
    feed = [
        episode(6, at=5000),  # started by accident
        episode(5, done=True),
        episode(4, is_playable=False, restrictions={"reason": "payment_required"}),
        episode(3, name="PRO Folge 3"),
        episode(2, at=120000),
        episode(1, done=True),
    ]

    def fake(service, items):
        async def handler(call):
            calls.append((service, dict(call.data)))
            if not call.return_response:
                return None
            offset = call.data.get("offset", 0)
            page = items[offset : offset + call.data["limit"]]
            return {"result": {"items": page, "total": len(items)}}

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

    args = {"podcast": "show", "skip": "pro "}
    result = await send(type=f"{DOMAIN}/podcast", **args)
    assert [e["name"] for e in result["episodes"]] == ["Folge 2", "Folge 5", "Folge 6"]
    assert result["position_ms"] == 120000
    result = await send(type=f"{DOMAIN}/podcast", skip_finished=True, **args)
    assert [e["name"] for e in result["episodes"]] == ["Folge 2", "Folge 6"]

    before = len(calls)
    await send(type=f"{DOMAIN}/podcast", **args)
    assert len(calls) == before  # from memory
    await send(type=f"{DOMAIN}/podcast", fresh=True, **args)
    assert len(calls) == before + 1

    await send(type=f"{DOMAIN}/podcast_play", skip_finished=True, **args)
    assert calls[-1][1]["uris"] == "spotify:episode:2,spotify:episode:6"
    assert calls[-1][1]["position_ms"] == 120000
    assert [c[0] for c in calls].count("search_shows") == 1  # show id is cached

    # a long feed is read from its oldest end
    feed[:] = [episode(n, done=n < 100) for n in range(120, 0, -1)]
    result = await send(type=f"{DOMAIN}/podcast", fresh=True, **args)
    assert result["episodes"][0]["name"] == "Folge 100"
    assert len(result["episodes"]) == 21

    # stored: one request is enough to see where listening goes on
    before = len(calls)
    result = await send(type=f"{DOMAIN}/podcast", fresh=True, **args)
    assert result["episodes"][0]["name"] == "Folge 100"
    assert len(calls) == before + 1

    # finishing more moves the start, new episodes are appended
    feed[:] = [episode(n, done=n < 110) for n in range(125, 0, -1)]
    result = await send(type=f"{DOMAIN}/podcast", fresh=True, **args)
    names = [e["name"] for e in result["episodes"]]
    assert names == [f"Folge {n}" for n in range(110, 126)]

    # the stored list survives a restart without any request
    hass.data[DOMAIN].feeds = None
    before = len(calls)
    result = await send(type=f"{DOMAIN}/podcast", **args)
    assert [e["name"] for e in result["episodes"]] == names
    assert len(calls) == before

    # an episode vanishing from the feed is noticed: full read again
    feed[:] = [e for e in feed if e["name"] != "Folge 5"]
    before = len(calls)
    result = await send(type=f"{DOMAIN}/podcast", fresh=True, **args)
    assert result["episodes"][0]["name"] == "Folge 110"
    assert len(calls) > before + 2

    # so is one removed while another appears (same total)
    feed[:] = [episode(126)] + [e for e in feed if e["name"] != "Folge 110"]
    result = await send(type=f"{DOMAIN}/podcast", fresh=True, **args)
    assert result["episodes"][0]["name"] == "Folge 111"
    assert result["episodes"][-1]["name"] == "Folge 126"

    # far from the newest end only the current page is read again
    feed[:] = [episode(n, done=n < 100) for n in range(600, 0, -1)]
    result = await send(type=f"{DOMAIN}/podcast", fresh=True, **args)
    assert result["episodes"][0]["name"] == "Folge 100"
    before = len(calls)
    result = await send(type=f"{DOMAIN}/podcast", fresh=True, **args)
    assert len(result["episodes"]) == 50
    assert len(calls) == before + 2  # newest page (count) and current page

    # more than a page finished elsewhere: read on until the current one
    feed[:] = [episode(n, done=n < 260) for n in range(600, 0, -1)]
    result = await send(type=f"{DOMAIN}/podcast", fresh=True, **args)
    assert [e["name"] for e in result["episodes"]] == [f"Folge {n}" for n in range(260, 310)]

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
    assert len(calls) > before  # asks Spotify again

    # some shows are listed oldest first: same result, playing order oldest first
    for total in (6, 130):
        feed[:] = [episode(n, done=n < total, at=7 if n == total else 0) for n in range(1, total + 1)]
        result = await send(type=f"{DOMAIN}/podcast", fresh=True, **args)
        assert [e["name"] for e in result["episodes"]] == [f"Folge {total}"]
        assert result["position_ms"] == 7
        feed[:] = [episode(n, done=n < total - 2) for n in range(1, total + 1)]
        result = await send(type=f"{DOMAIN}/podcast", fresh=True, **args)
        assert [e["name"] for e in result["episodes"]] == [
            f"Folge {n}" for n in range(total - 2, total + 1)
        ]
