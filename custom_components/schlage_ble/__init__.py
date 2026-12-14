"""Local Schlage Sense support."""

from homeassistant.const import Platform

from .runtime import Runtime

PLATFORMS = [Platform.LOCK, Platform.SENSOR]


async def async_setup_entry(hass, entry):
    runtime = entry.runtime_data = Runtime(hass, entry)
    if await runtime.ready():
        await runtime.async_refresh()
        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
        runtime.loaded = True
    return True


async def async_unload_entry(hass, entry):
    return (
        not entry.runtime_data.loaded
        or await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    )
