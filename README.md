# Spotify Albums

Search an artist, see the albums, and play them, or append them to the current playlist, on the device Spotify is already using.

Requires [SpotifyPlus](https://github.com/thlucas1/homeassistantcomponent_spotifyplus), set up and authorized.

1. HACS → ⋮ → Custom repositories → add this repository, type **Integration**, then download it.
2. Restart Home Assistant.
3. Settings → Devices & services → Add integration → **Spotify Albums**, choose the SpotifyPlus player.
4. Reload the browser, edit a dashboard, Add card → **Spotify Albums**.

## Fixed artist (card without search box)

1. Edit a dashboard → **Add card** → **Spotify Albums**.
2. Enter the artist name in **Fixed artist (empty = search box)** and save.

The card loads that artist's albums by itself. Add one card per artist.
To get the search box back, clear the field.

The same in YAML (card → **Show code editor**):

```yaml
type: custom:spotify-albums-card
artist: ABBA
```

The best match for the name is used, so write it as Spotify does.

## Cache

Album lists are kept for 7 days (configurable), also across restarts, to save Spotify quota. A new release can take that long to show up. To refresh sooner, delete `.storage/spotify_albums.albums` and restart.

## Quota lockout

If Spotify answers a search with a retry time, no further searches are sent until then, also after a restart. Cached artists still load. To lift it by hand, delete `.storage/spotify_albums.lockout` and restart.

If only the album list is blocked, the card looks the albums up through Spotify search instead (first 100 hits, marked "may be incomplete"). That result is replaced by the full list after the lockout.

## Podcast card

Add card → **Spotify Podcast**. Search a podcast, or enter a **Fixed podcast** in the card editor.

It starts at the oldest episode you have not finished (resuming it if started) and plays on towards the newest, up to 50. Turn on **Skip already finished episodes** to leave out finished ones further along. Episodes Spotify reports as not playable are left out. If subscriber episodes still show up, put words from their titles in **Skip titles containing** (comma separated).

Pressing Play replaces what is playing and turns shuffle off. The episode list is kept for 30 minutes; the refresh button and Play always read it fresh.

The card stores the episode list, also across restarts. Later it asks Spotify only for the place where you are listening, and for newer episodes when the playlist needs them: usually one or two requests. It reads everything again after 30 days (configurable). Until then, an older episode you mark as unplayed is not noticed, and with **Skip already finished episodes** one you finished far ahead may still be listed. The stored list is shown for 24 hours (configurable); **Play** and the refresh button always ask Spotify.

## Settings

The integration's **Configure** button changes the player, the album cache time (days) and the podcast cache time (minutes, 0 = off, default 1440).

## YAML examples

`examples/` holds the earlier YAML-only versions (SpotifyPlus and Music Assistant). They are not needed with the integration.
