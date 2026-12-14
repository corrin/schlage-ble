"""Render each lock record separately, including records retrieved after an outage."""

from homeassistant.components.logbook import LOGBOOK_ENTRY_MESSAGE, LOGBOOK_ENTRY_NAME
from homeassistant.core import callback
from homeassistant.util import dt

from .runtime import DOMAIN


@callback
def async_describe_events(hass, async_describe_event):
    @callback
    def describe(event):
        data = event.data
        entry = hass.config_entries.async_get_entry(data["entry_id"])
        action = data["action"].replace("_", " ")
        if data.get("name"):
            action += f" ({data['name']})"
        occurred = dt.as_local(dt.parse_datetime(data["occurred_at"]))
        return {
            LOGBOOK_ENTRY_NAME: entry.title if entry else "Schlage Sense",
            LOGBOOK_ENTRY_MESSAGE: f"{action} at {occurred.isoformat()}",
        }

    async_describe_event(DOMAIN, "schlage_ble_activity", describe)
