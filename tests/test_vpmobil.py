from pathlib import Path
import re

from freezegun import freeze_time
import pytest

from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from custom_components.vpmobil import DOMAIN

BASE = "https://www.stundenplan24.de/123/mobil/mobdaten/"
XML = (Path(__file__).parent / "plan.xml").read_bytes()


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    yield


@freeze_time("2026-12-08 10:00:00")  # Tuesday: no plan today, next plan Wed 09.12.
async def test_flow_and_sensors(hass: HomeAssistant, aioclient_mock) -> None:
    aioclient_mock.get(BASE + "Klassen.xml", content=XML)
    aioclient_mock.get(BASE + "PlanKl20261209.xml", content=XML)
    aioclient_mock.get(re.compile(re.escape(BASE) + "PlanKl.*"), status=404)

    flow = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    flow = await hass.config_entries.flow.async_configure(
        flow["flow_id"], {"school": " 123 ", "username": "schueler", "password": "pw"}
    )
    assert flow["step_id"] == "class"
    flow = await hass.config_entries.flow.async_configure(flow["flow_id"], {"class": "05/1"})
    assert flow["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()

    assert hass.states.get("sensor.vpmobil_05_1_today").state == "unknown"
    nxt = hass.states.get("sensor.vpmobil_05_1_next_school_day")
    assert nxt.state == "2"
    assert nxt.attributes["date"] == "2026-12-09"
    assert nxt.attributes["first_lesson"] == "07:30"
    assert nxt.attributes["info"] == ["Testinfo"]
    assert [c["lesson"] for c in nxt.attributes["changes"]] == [2, 3]


async def test_wrong_password(hass: HomeAssistant, aioclient_mock) -> None:
    aioclient_mock.get(BASE + "Klassen.xml", status=401)
    flow = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    flow = await hass.config_entries.flow.async_configure(
        flow["flow_id"], {"school": "123", "username": "schueler", "password": "bad"}
    )
    assert flow["errors"] == {"base": "invalid_auth"}


@freeze_time("2026-12-08 10:00:00")
async def test_course_filter(hass: HomeAssistant, aioclient_mock) -> None:
    aioclient_mock.get(BASE + "Klassen.xml", content=XML)
    aioclient_mock.get(BASE + "PlanKl20261209.xml", content=XML)
    aioclient_mock.get(re.compile(re.escape(BASE) + "PlanKl.*"), status=404)

    flow = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    flow = await hass.config_entries.flow.async_configure(
        flow["flow_id"], {"school": "123", "username": "schueler", "password": "pw"}
    )
    flow = await hass.config_entries.flow.async_configure(flow["flow_id"], {"class": "JG12"})
    assert flow["step_id"] == "courses"
    flow = await hass.config_entries.flow.async_configure(flow["flow_id"], {"courses": ["ma1", "en3"]})
    assert flow["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()

    nxt = hass.states.get("sensor.vpmobil_jg12_next_school_day")
    # ma1 kept, MA1 (other case) dropped, cancelled en3 found via Nr, course-less excursion kept
    assert [(l["course"], l["subject"]) for l in nxt.attributes["lessons"]] == [
        ("ma1", "ma1"), ("en3", "---"), ("", "Exk")
    ]
    assert nxt.state == "1"

    # options flow: change courses, entry reloads with the new filter
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    flow = await hass.config_entries.options.async_configure(flow["flow_id"], {"courses": ["MA1"]})
    await hass.async_block_till_done()
    nxt = hass.states.get("sensor.vpmobil_jg12_next_school_day")
    assert [l["course"] for l in nxt.attributes["lessons"]] == ["MA1", ""]
