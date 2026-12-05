from pathlib import Path
import re

from freezegun import freeze_time
import pytest

from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from custom_components.vpmobil import DOMAIN, api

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

    # A reported cancellation still matters when the historical time matches today's actual end.
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    coordinator = entry.runtime_data
    coordinator.history["2026-12-02"] = "10:10"
    coordinator.data["next"]["lessons"].append(
        dict(nxt.attributes["lessons"][-1], end="10:55", cancelled=True)
    )
    coordinator.async_set_updated_data(coordinator.data)
    updated = hass.states.get(nxt.entity_id).attributes
    assert updated["usual_last_lesson"] == updated["last_lesson"] == "10:10"
    assert updated["last_lesson_changed"] is True
    assert updated["expected_last_lesson"] == "10:55"

    # options flow: change courses, entry reloads with the new filter
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    flow = await hass.config_entries.options.async_configure(flow["flow_id"], {"courses": ["MA1"]})
    await hass.async_block_till_done()
    nxt = hass.states.get("sensor.vpmobil_jg12_next_school_day")
    assert [l["course"] for l in nxt.attributes["lessons"]] == ["MA1", ""]


def test_clean_and_usual_end() -> None:
    def les(end, changed=False, cancelled=False):
        return {"end": end, "changed": changed, "cancelled": cancelled}

    assert api.clean_end({"lessons": [les("12:05"), les("12:50")]}) == "12:50"
    assert api.clean_end({"lessons": [les("12:05"), les("12:50", cancelled=True)]}) is None  # cut short
    assert api.clean_end({"lessons": [les("12:05"), les("12:50", changed=True)]}) is None  # maybe added
    assert api.clean_end({"lessons": [les("12:50", cancelled=True)]}) is None
    # Mondays (2026-11-30, -23, -16, -09): 12:50 twice beats the newer 14:25; Tuesday ignored
    h = {"2026-11-30": "14:25", "2026-11-23": "12:50", "2026-11-16": "12:50", "2026-11-09": None, "2026-12-01": "15:15"}
    assert api.usual_end(h, 0) == "12:50"
    assert api.usual_end({"2026-11-30": "14:25", "2026-11-23": "12:50"}, 0) == "14:25"  # tie: newest
    assert api.usual_end(h, 4) is None


@pytest.mark.parametrize("past_end", ["09:45", "10:55"])
@freeze_time("2026-12-08 10:00:00")
async def test_usual_end_learned(hass: HomeAssistant, aioclient_mock, past_end) -> None:
    past = XML.replace(b"20261209", b"20261202").replace(b"<Ende>10:10</Ende><Fa>Exk", f"<Ende>{past_end}</Ende><Fa>Exk".encode())
    aioclient_mock.get(BASE + "Klassen.xml", content=XML)
    aioclient_mock.get(BASE + "PlanKl20261209.xml", content=XML)
    past = past.replace(b"<Fa>Exk</Fa>", b"<Fa>Exk</Fa><Ku2>ma1</Ku2>")
    aioclient_mock.get(BASE + "PlanKl20261202.xml", content=past)
    aioclient_mock.get(re.compile(re.escape(BASE) + "PlanKl.*"), status=404)

    flow = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    flow = await hass.config_entries.flow.async_configure(
        flow["flow_id"], {"school": "123", "username": "schueler", "password": "pw"}
    )
    flow = await hass.config_entries.flow.async_configure(flow["flow_id"], {"class": "JG12"})
    flow = await hass.config_entries.flow.async_configure(flow["flow_id"], {"courses": ["ma1", "en3"]})
    await hass.async_block_till_done()

    nxt = hass.states.get("sensor.vpmobil_jg12_next_school_day")
    assert nxt.attributes["last_lesson"] == "10:10"
    assert nxt.attributes["usual_last_lesson"] == past_end
    assert nxt.attributes["expected_last_lesson"] == past_end
    assert nxt.attributes["last_lesson_changed"] is True
    # each past day is fetched once: a refresh does not ask for 02.12. again
    calls = len(aioclient_mock.mock_calls)
    await hass.config_entries.async_entries(DOMAIN)[0].runtime_data.async_refresh()
    assert sum("PlanKl20261202" in str(c[1]) for c in aioclient_mock.mock_calls[calls:]) == 0

    entry = hass.config_entries.async_entries(DOMAIN)[0]
    await hass.config_entries.async_reload(entry.entry_id)
    assert hass.states.get(nxt.entity_id).attributes["usual_last_lesson"] == past_end
    assert sum("PlanKl20261202" in str(c[1]) for c in aioclient_mock.mock_calls[calls:]) == 0

    # Dropping the course that set the old end triggers a backfill for the new selection.
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    await hass.config_entries.options.async_configure(flow["flow_id"], {"courses": ["MA1"]})
    await hass.async_block_till_done()
    assert hass.states.get(nxt.entity_id).attributes["usual_last_lesson"] == "08:15"
