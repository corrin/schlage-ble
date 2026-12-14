import re

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.helpers.selector import (
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .runtime import DOMAIN, connect

SECRET = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))


class Flow(config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return Options()

    async def async_step_user(self, user_input=None):
        errors = {}
        if user_input is not None:
            address = user_input["address"].strip().upper()
            await self.async_set_unique_id(address)
            self._abort_if_unique_id_configured()
            try:
                if not re.fullmatch(r"(?:[0-9A-F]{2}:){5}[0-9A-F]{2}", address):
                    raise ValueError
                async with connect(self.hass, address) as link:
                    await link.open()
            except Exception:  # noqa: BLE001 - keep third-party exception details out of access logs
                errors["base"] = "cannot_connect"
            else:
                return self.async_create_entry(
                    title=user_input["name"], data={"address": address}
                )
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required("address"): str,
                    vol.Required("name", default="Schlage Sense"): str,
                }
            ),
            errors=errors,
        )


class Options(config_entries.OptionsFlow):
    async def async_step_init(self, user_input=None):
        record = await self.config_entry.runtime_data.keys.async_load()
        if not record or record.get("stage") == "paired":
            return await self.async_step_owner()
        if record.get("stage") != "ready":
            return self.async_abort(reason="uncertain")
        return await self.async_step_manage()

    async def async_step_owner(self, user_input=None):
        errors = {}
        if user_input is not None:
            if not user_input.get("confirm"):
                errors["base"] = "confirm"
            else:
                try:
                    await self.config_entry.runtime_data.setup_owner(
                        user_input.get("code")
                    )
                except Exception:  # noqa: BLE001 - keep third-party exception details out of access logs
                    errors["base"] = "failed"
                else:
                    self.hass.config_entries.async_schedule_reload(
                        self.config_entry.entry_id
                    )
                    return self.async_create_entry(title="", data={})
        return self.async_show_form(
            step_id="owner",
            data_schema=vol.Schema(
                {
                    vol.Optional("code"): SECRET,
                    vol.Required("confirm", default=False): bool,
                }
            ),
            errors=errors,
        )

    async def async_step_manage(self, user_input=None):
        errors = {}
        if user_input is not None:
            runtime = self.config_entry.runtime_data
            try:
                if user_input["action"] == "restore":
                    if not user_input.get("confirm"):
                        raise ValueError
                    await runtime.restore()
                else:
                    await runtime.change(
                        user_input["action"],
                        user_input["name"],
                        user_input["code"],
                        user_input.get("disabled", False),
                    )
            except Exception:  # noqa: BLE001 - keep third-party exception details out of access logs
                errors["base"] = "failed"
            else:
                return self.async_create_entry(title="", data={})
        return self.async_show_form(
            step_id="manage",
            data_schema=vol.Schema(
                {
                    vol.Required("action"): vol.In(
                        ["verify", "add", "enable", "disable", "revoke", "restore"]
                    ),
                    vol.Optional("name"): str,
                    vol.Optional("code"): SECRET,
                    vol.Optional("disabled", default=False): bool,
                    vol.Optional("confirm", default=False): bool,
                }
            ),
            errors=errors,
        )
