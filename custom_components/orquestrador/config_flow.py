"""Configuração pela interface: endereço do orquestrador, token e identidade."""

from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .client import OrquestradorError, check_health, send_message
from .const import CONF_API_TOKEN, CONF_URL, CONF_USER_ID, DEFAULT_URL, DEFAULT_USER_ID, DOMAIN


def _schema(defaults: dict[str, Any]) -> vol.Schema:
    return vol.Schema(
        {
            vol.Required(CONF_URL, default=defaults.get(CONF_URL, DEFAULT_URL)): str,
            vol.Required(CONF_API_TOKEN, default=defaults.get(CONF_API_TOKEN, "")): str,
            vol.Required(CONF_USER_ID, default=defaults.get(CONF_USER_ID, DEFAULT_USER_ID)): str,
        }
    )


class OrquestradorConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            session = async_get_clientsession(self.hass)
            url = user_input[CONF_URL].rstrip("/")
            user_input[CONF_URL] = url
            if not await check_health(session, url):
                errors["base"] = "cannot_connect"
            else:
                try:
                    # Valida token e identidade com um pedido curto (gasta poucos tokens).
                    await send_message(
                        session, url, user_input[CONF_API_TOKEN], user_input[CONF_USER_ID],
                        "Teste de conexão do Home Assistant. Responda só: ok.",
                    )
                except OrquestradorError as err:
                    errors["base"] = "invalid_auth" if "token" in str(err) or "reconhece" in str(err) else "unknown"
            if not errors:
                await self.async_set_unique_id(url)
                self._abort_if_unique_id_configured()
                return self.async_create_entry(title="Orquestrador de IA", data=user_input)
        return self.async_show_form(
            step_id="user", data_schema=_schema(user_input or {}), errors=errors
        )
