from homeassistant.components.lock import LockEntity
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.update_coordinator import CoordinatorEntity


async def async_setup_entry(hass, entry, async_add_entities):
    async_add_entities([Bolt(entry.runtime_data)])


class Bolt(CoordinatorEntity, LockEntity):
    def __init__(self, runtime):
        super().__init__(runtime)
        self._attr_unique_id = runtime.address
        self._attr_name = runtime.config_entry.title

    @property
    def is_locked(self):
        return self.coordinator.data.locked if self.coordinator.data else None

    @property
    def is_jammed(self):
        return self.coordinator.data.jammed if self.coordinator.data else None

    async def _move(self, value):
        try:
            await self.coordinator.command(value)
        except Exception:  # noqa: BLE001 - keep third-party exception details out of access logs
            await self.coordinator.async_request_refresh()
            raise HomeAssistantError("Sense bolt position unverified") from None

    async def async_lock(self, **kwargs):
        await self._move(True)

    async def async_unlock(self, **kwargs):
        await self._move(False)
