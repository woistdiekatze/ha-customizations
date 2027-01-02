"""Pick the SpotifyPlus player at setup; change it later under Configure."""

import voluptuous as vol

from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.helpers import selector

from .const import (
    CONF_ALBUM_DAYS,
    CONF_FINISHED_DAYS,
    CONF_PLAYER,
    CONF_PODCAST_MINUTES,
    DEFAULT_ALBUM_DAYS,
    DEFAULT_FINISHED_DAYS,
    DEFAULT_PODCAST_MINUTES,
    DOMAIN,
    SPOTIFYPLUS,
)


def _schema(default: str | None = None) -> vol.Schema:
    key = vol.Required(CONF_PLAYER, default=default) if default else vol.Required(CONF_PLAYER)
    return vol.Schema(
        {
            key: selector.EntitySelector(
                selector.EntitySelectorConfig(domain="media_player", integration=SPOTIFYPLUS)
            )
        }
    )


def _number(low: int, high: int, unit: str):
    return vol.All(
        selector.NumberSelector(
            selector.NumberSelectorConfig(
                min=low, max=high, mode="box", unit_of_measurement=unit
            )
        ),
        vol.Coerce(int),
    )


class SpotifyAlbumsConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Initial setup."""

    VERSION = 1

    async def async_step_user(self, user_input=None):
        if user_input is not None:
            return self.async_create_entry(title="Spotify Albums", data=user_input)
        return self.async_show_form(step_id="user", data_schema=_schema())

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return SpotifyAlbumsOptionsFlow()


class SpotifyAlbumsOptionsFlow(config_entries.OptionsFlow):
    """Change the player later."""

    async def async_step_init(self, user_input=None):
        if user_input is not None:
            return self.async_create_entry(data=user_input)
        entry = self.config_entry
        current = entry.options.get(CONF_PLAYER, entry.data.get(CONF_PLAYER))
        schema = _schema(current).extend(
            {
                vol.Required(
                    CONF_ALBUM_DAYS,
                    default=entry.options.get(CONF_ALBUM_DAYS, DEFAULT_ALBUM_DAYS),
                ): _number(1, 365, "d"),
                vol.Required(
                    CONF_PODCAST_MINUTES,
                    default=entry.options.get(CONF_PODCAST_MINUTES, DEFAULT_PODCAST_MINUTES),
                ): _number(0, 10080, "min"),
                vol.Required(
                    CONF_FINISHED_DAYS,
                    default=entry.options.get(CONF_FINISHED_DAYS, DEFAULT_FINISHED_DAYS),
                ): _number(0, 365, "d"),
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema)
