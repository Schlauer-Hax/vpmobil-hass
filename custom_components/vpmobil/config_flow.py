from __future__ import annotations

from collections.abc import Mapping
from typing import Any
import xml.etree.ElementTree as ET

import voluptuous as vol

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
)

from . import CONF_CLASS, CONF_COURSES, CONF_SCHOOL, DOMAIN, api

LOGIN_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_SCHOOL): str,
        vol.Required(CONF_USERNAME, default="schueler"): str,
        vol.Required(CONF_PASSWORD): str,
    }
)


async def _fetch(hass: HomeAssistant, login: Mapping[str, Any]) -> ET.Element:
    """Latest plan, raises VpMobilError (incl. auth) if unavailable."""
    root = await api.fetch(
        async_get_clientsession(hass),
        login[CONF_SCHOOL],
        login[CONF_USERNAME],
        login[CONF_PASSWORD],
        "Klassen.xml",
    )
    if root is None:
        raise api.VpMobilError("Klassen.xml missing")
    return root


def _error(err: api.VpMobilError) -> str:
    return "invalid_auth" if isinstance(err, api.VpMobilAuthError) else "cannot_connect"


def _courses_schema(courses: dict[str, str], default: list[str]) -> vol.Schema:
    options = [SelectOptionDict(value=c, label=f"{c} ({t})" if t else c) for c, t in courses.items()]
    return vol.Schema(
        {
            vol.Optional(CONF_COURSES, default=default): SelectSelector(
                SelectSelectorConfig(options=options, multiple=True, mode=SelectSelectorMode.LIST)
            )
        }
    )


class VpMobilConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    def __init__(self) -> None:
        self._login: dict[str, Any] = {}
        self._root: ET.Element | None = None

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> VpMobilOptionsFlow:
        return VpMobilOptionsFlow()

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors = {}
        if user_input is not None:
            user_input[CONF_SCHOOL] = user_input[CONF_SCHOOL].strip()
            try:
                self._root = await _fetch(self.hass, user_input)
            except api.VpMobilError as err:
                errors["base"] = _error(err)
            else:
                self._login = user_input
                return await self.async_step_class()
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(LOGIN_SCHEMA, user_input),
            errors=errors,
        )

    async def async_step_class(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            await self.async_set_unique_id(f"{self._login[CONF_SCHOOL]}_{user_input[CONF_CLASS]}")
            self._abort_if_unique_id_configured()
            self._login.update(user_input)
            if api.courses(self._root, user_input[CONF_CLASS]):
                return await self.async_step_courses()
            return self.async_create_entry(title=user_input[CONF_CLASS], data=self._login)
        return self.async_show_form(
            step_id="class",
            data_schema=vol.Schema(
                {vol.Required(CONF_CLASS): SelectSelector(SelectSelectorConfig(options=api.classes(self._root)))}
            ),
        )

    async def async_step_courses(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(
                title=self._login[CONF_CLASS], data=self._login, options=user_input
            )
        return self.async_show_form(
            step_id="courses",
            data_schema=_courses_schema(api.courses(self._root, self._login[CONF_CLASS]), []),
        )

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        entry = self._get_reauth_entry()
        errors = {}
        if user_input is not None:
            login = {**entry.data, **user_input}
            try:
                await _fetch(self.hass, login)
            except api.VpMobilError as err:
                errors["base"] = _error(err)
            else:
                return self.async_update_reload_and_abort(entry, data=login)
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_USERNAME, default=entry.data[CONF_USERNAME]): str,
                    vol.Required(CONF_PASSWORD): str,
                }
            ),
            errors=errors,
        )


class VpMobilOptionsFlow(OptionsFlowWithReload):
    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(data=user_input)
        try:
            root = await _fetch(self.hass, self.config_entry.data)
        except api.VpMobilError as err:
            return self.async_abort(reason=_error(err))
        courses = api.courses(root, self.config_entry.data[CONF_CLASS])
        # keep selected courses selectable even if the latest plan dropped them
        for c in self.config_entry.options.get(CONF_COURSES, []):
            courses.setdefault(c, "")
        return self.async_show_form(
            step_id="init",
            data_schema=_courses_schema(courses, self.config_entry.options.get(CONF_COURSES, [])),
        )
