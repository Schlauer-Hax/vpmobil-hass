from __future__ import annotations

from homeassistant.components.sensor import SensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import CONF_CLASS, CONF_SCHOOL, DOMAIN, VpMobilCoordinator, api


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    async_add_entities(VpMobilSensor(entry.runtime_data, key) for key in ("today", "next"))


class VpMobilSensor(CoordinatorEntity[VpMobilCoordinator], SensorEntity):
    """State = number of changed or cancelled lessons; full plan in the attributes."""

    _attr_has_entity_name = True
    _unrecorded_attributes = frozenset({"lessons", "changes", "info"})

    def __init__(self, coordinator: VpMobilCoordinator, key: str) -> None:
        super().__init__(coordinator)
        data = coordinator.config_entry.data
        uid = f"{data[CONF_SCHOOL]}_{data[CONF_CLASS]}"
        self._key = key
        self._attr_translation_key = key
        self._attr_unique_id = f"{uid}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, uid)},
            name=f"VpMobil {data[CONF_CLASS]}",
            manufacturer="stundenplan24",
            entry_type=DeviceEntryType.SERVICE,
        )

    @property
    def _plan(self) -> dict | None:
        return self.coordinator.data[self._key]

    @property
    def native_value(self) -> int | None:
        if (plan := self._plan) is None:
            return None
        return sum(les["changed"] or les["cancelled"] for les in plan["lessons"])

    @property
    def extra_state_attributes(self) -> dict | None:
        if (plan := self._plan) is None:
            return None
        lessons = plan["lessons"]
        last = max((l["end"] for l in lessons if not l["cancelled"] and l["end"]), default=None)
        usual = api.usual_end(self.coordinator.history, plan["date"].weekday())
        scheduled = max((l["end"] for l in lessons if l["end"]), default=None)
        # A cancelled final period gives a direct comparison, even on an atypical timetable.
        expected = scheduled if scheduled != last else usual
        return {
            "date": plan["date"].isoformat(),
            "updated": plan["updated"],
            "info": plan["info"],
            "first_lesson": min((l["begin"] for l in lessons if not l["cancelled"]), default=None),
            "last_lesson": last,
            "usual_last_lesson": usual,
            "expected_last_lesson": expected,
            "last_lesson_changed": expected is not None and last != expected,
            "changes": [l for l in lessons if l["changed"] or l["cancelled"]],
            "lessons": lessons,
        }
