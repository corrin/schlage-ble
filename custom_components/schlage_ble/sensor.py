from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.helpers.update_coordinator import CoordinatorEntity


async def async_setup_entry(hass, entry, async_add_entities):
    async_add_entities(
        [Reading(entry.runtime_data, key) for key in ("battery", "activity")]
    )


class Reading(CoordinatorEntity, SensorEntity):
    def __init__(self, runtime, key):
        super().__init__(runtime)
        self.key = key
        self._attr_unique_id = f"{runtime.address}_{key}"
        self._attr_name = f"{runtime.config_entry.title} {key}"
        if key == "battery":
            self._attr_device_class = SensorDeviceClass.BATTERY
            self._attr_native_unit_of_measurement = "%"

    @property
    def native_value(self):
        runtime = self.coordinator
        if self.key == "battery":
            return runtime.data.battery if runtime.data else None
        return runtime.last["action"] if runtime.last else None

    @property
    def extra_state_attributes(self):
        return self.coordinator.last if self.key == "activity" else None
