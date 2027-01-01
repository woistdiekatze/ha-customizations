"""Pick the SpotifyPlus player at setup; change it later under Configure."""

import voluptuous as vol

from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.helpers import selector

from .const import CONF_PLAYER, DOMAIN, SPOTIFYPLUS


def _schema(default: str | None = None) -> vol.Schema:
    key = vol.Required(CONF_PLAYER, default=default) if default else vol.Required(CONF_PLAYER)
    return vol.Schema(
        {
            key: selector.EntitySelector(
                selector.EntitySelectorConfig(domain="media_player", integration=SPOTIFYPLUS)
            )
        }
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
        return self.async_show_form(step_id="init", data_schema=_schema(current))
