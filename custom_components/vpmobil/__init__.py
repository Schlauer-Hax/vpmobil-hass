"""VpMobil (stundenplan24) substitution plans."""

from __future__ import annotations

from datetime import timedelta
import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME, Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from . import api

DOMAIN = "vpmobil"
CONF_SCHOOL = "school"
CONF_CLASS = "class"
CONF_COURSES = "courses"
# How far ahead to look for the next published plan (covers holidays without hammering the server)
LOOKAHEAD_DAYS = 14

_LOGGER = logging.getLogger(__name__)


class VpMobilCoordinator(DataUpdateCoordinator[dict]):
    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} {entry.data[CONF_CLASS]}",
            update_interval=timedelta(minutes=15),
        )
        self.session = async_get_clientsession(hass)

    async def _fetch_plan(self, day) -> dict | None:
        d = self.config_entry.data
        root = await api.fetch(
            self.session, d[CONF_SCHOOL], d[CONF_USERNAME], d[CONF_PASSWORD], api.plan_file(day)
        )
        return None if root is None else api.parse_plan(
            root, d[CONF_CLASS], self.config_entry.options.get(CONF_COURSES)
        )

    async def _async_update_data(self) -> dict:
        today = dt_util.now().date()
        try:
            data = {"today": await self._fetch_plan(today), "next": None}
            for i in range(1, LOOKAHEAD_DAYS + 1):
                day = today + timedelta(days=i)
                if day.weekday() < 5 and (plan := await self._fetch_plan(day)):
                    data["next"] = plan
                    break
        except api.VpMobilAuthError as err:
            raise ConfigEntryAuthFailed from err
        except api.VpMobilError as err:
            raise UpdateFailed(str(err)) from err
        return data


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    entry.runtime_data = coordinator = VpMobilCoordinator(hass, entry)
    await coordinator.async_config_entry_first_refresh()
    await hass.config_entries.async_forward_entry_setups(entry, [Platform.SENSOR])
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, [Platform.SENSOR])
