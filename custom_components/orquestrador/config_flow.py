"""Configuração pela interface: endereço do orquestrador, token e identidade."""

from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.core import callback
from homeassistant.helpers import selector
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .client import OrquestradorError, check_health, send_message
from .const import (
    CONF_ALVO_FIM_S,
    CONF_API_TOKEN,
    CONF_IDENTIFICAR,
    CONF_STT_BASE,
    CONF_URL,
    CONF_USER_ID,
    CONF_VOZ_URL,
    DEFAULT_ALVO_FIM_S,
    DEFAULT_STT_BASE,
    DEFAULT_USER_ID,
    DOMAIN,
)
from .voz import url_padrao


def _schema(defaults: dict[str, Any]) -> vol.Schema:
    return vol.Schema(
        {
            vol.Required(CONF_URL, default=defaults.get(CONF_URL, vol.UNDEFINED)): str,
            vol.Required(CONF_API_TOKEN, default=defaults.get(CONF_API_TOKEN, "")): str,
            vol.Required(CONF_USER_ID, default=defaults.get(CONF_USER_ID, DEFAULT_USER_ID)): str,
        }
    )


class OrquestradorConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> "OrquestradorOptionsFlow":
        return OrquestradorOptionsFlow()

    async def _validate(self, user_input: dict[str, Any]) -> dict[str, str]:
        session = async_get_clientsession(self.hass)
        user_input[CONF_URL] = user_input[CONF_URL].rstrip("/")
        url = user_input[CONF_URL]
        if not await check_health(session, url):
            return {"base": "cannot_connect"}
        try:
            # Valida token e identidade com um pedido curto (gasta poucos tokens).
            await send_message(
                session, url, user_input[CONF_API_TOKEN], user_input[CONF_USER_ID],
                "Teste de conexão do Home Assistant. Responda só: ok.",
            )
        except OrquestradorError as err:
            return {"base": "invalid_auth" if "token" in str(err) or "reconhece" in str(err) else "unknown"}
        return {}

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            errors = await self._validate(user_input)
            if not errors:
                return self.async_create_entry(title="Orquestrador de IA", data=user_input)
        return self.async_show_form(
            step_id="user", data_schema=_schema(user_input or {}), errors=errors
        )

    async def async_step_reconfigure(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Troca endereço, token ou identidade sem apagar a integração (e as opções dela)."""
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            errors = await self._validate(user_input)
            if not errors:
                return self.async_update_reload_and_abort(entry, data=user_input)
        return self.async_show_form(
            step_id="reconfigure", data_schema=_schema(user_input or dict(entry.data)), errors=errors
        )


class OrquestradorOptionsFlow(OptionsFlow):
    """Identificação de quem fala: liga/desliga, endereço do serviço de voz e a
    transcrição para onde o áudio é repassado."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(data=user_input)
        opts = self.config_entry.options
        schema = vol.Schema(
            {
                vol.Required(CONF_IDENTIFICAR, default=opts.get(CONF_IDENTIFICAR, False)): bool,
                vol.Required(
                    CONF_VOZ_URL, default=opts.get(CONF_VOZ_URL) or url_padrao(self.config_entry.data[CONF_URL])
                ): str,
                vol.Required(CONF_STT_BASE, default=opts.get(CONF_STT_BASE, DEFAULT_STT_BASE)): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="stt")
                ),
                vol.Required(CONF_ALVO_FIM_S, default=opts.get(CONF_ALVO_FIM_S, DEFAULT_ALVO_FIM_S)): selector.NumberSelector(
                    selector.NumberSelectorConfig(min=0.5, max=5, step=0.5, unit_of_measurement="s", mode=selector.NumberSelectorMode.BOX)
                ),
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema)
