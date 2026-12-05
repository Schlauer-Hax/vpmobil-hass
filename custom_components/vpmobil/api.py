"""stundenplan24 / VpMobil client. No Home Assistant imports so it can run standalone."""

from __future__ import annotations

from collections import Counter
from datetime import date, datetime
import xml.etree.ElementTree as ET

import aiohttp

BASE_URL = "https://www.stundenplan24.de/{school}/mobil/mobdaten/"


class VpMobilError(Exception):
    """Request failed."""


class VpMobilAuthError(VpMobilError):
    """Wrong school number or credentials."""


async def fetch(
    session: aiohttp.ClientSession, school: str, username: str, password: str, file: str
) -> ET.Element | None:
    """Fetch and parse one XML file, None if it does not exist (no plan for that day)."""
    try:
        async with session.get(
            BASE_URL.format(school=school) + file,
            auth=aiohttp.BasicAuth(username, password),
            timeout=aiohttp.ClientTimeout(total=30),
        ) as resp:
            if resp.status == 401:
                raise VpMobilAuthError
            if resp.status == 404:
                return None
            resp.raise_for_status()
            return ET.fromstring(await resp.read())
    except (aiohttp.ClientError, TimeoutError, ET.ParseError) as err:
        raise VpMobilError(str(err)) from err


def classes(root: ET.Element) -> list[str]:
    return [k.findtext("Kurz") for k in root.iter("Kl")]


def _class(root: ET.Element, cls: str) -> ET.Element | None:
    return next((k for k in root.iter("Kl") if k.findtext("Kurz") == cls), None)


def courses(root: ET.Element, cls: str) -> dict[str, str]:
    """Course name -> teacher, as in the app's "Unterricht auswählen". Names are case-sensitive."""
    kl = _class(root, cls)
    return {} if kl is None else {k.text: k.get("KLe", "") for k in kl.iterfind("Kurse/Ku/KKz")}


def parse_plan(root: ET.Element, cls: str, selected: list[str] | None = None) -> dict:
    """Plan of one class. A lesson counts as changed if any field carries a *Ae marker.

    With `selected` courses, lessons of other courses are dropped; lessons without a course stay.
    """
    kopf = root.find("Kopf")
    kl = _class(root, cls)
    group = {} if kl is None else {u.text: u.get("UeGr") for u in kl.iterfind("Unterricht/Ue/UeNr")}
    lessons = []
    for std in [] if kl is None else kl.iterfind("Pl/Std"):
        course = std.findtext("Ku2") or group.get(std.findtext("Nr"))
        if selected and course and course not in selected:
            continue
        subject = std.findtext("Fa") or ""
        lessons.append(
            {
                "lesson": int(std.findtext("St")),
                "begin": std.findtext("Beginn"),
                "end": std.findtext("Ende"),
                "subject": subject,
                "course": course or "",  # Oberstufe: course even when Fa is "---"
                "teacher": std.findtext("Le") or "",
                "room": std.findtext("Ra") or "",
                "info": std.findtext("If") or "",
                "changed": any(e.attrib for e in std),
                "cancelled": subject == "---",
            }
        )
    file = kopf.findtext("datei")  # PlanKl20261209.xml
    return {
        "date": datetime.strptime(file[6:14], "%Y%m%d").date(),
        "updated": kopf.findtext("zeitstempel"),
        "info": [z.text for z in root.iterfind("ZusatzInfo/ZiZeile") if z.text],
        "lessons": lessons,
    }


def clean_end(plan: dict) -> str | None:
    """End of the day if it ran as usual: the last lesson is unchanged and nothing after it was cancelled."""
    lessons = plan["lessons"]
    if not lessons or any(not lesson["end"] for lesson in lessons):
        return None
    end = max(lesson["end"] for lesson in lessons)
    last = [lesson for lesson in lessons if lesson["end"] == end and not lesson["cancelled"]]
    return end if last and all(not lesson["changed"] for lesson in last) else None


def usual_end(history: dict[str, str | None], weekday: int) -> str | None:
    """Most common of the last four clean ends for this weekday. Ties favor the newest."""
    ends = [
        end for day, end in sorted(history.items(), reverse=True)
        if end and date.fromisoformat(day).weekday() == weekday
    ]
    return Counter(ends[:4]).most_common(1)[0][0] if ends else None


def plan_file(day: date) -> str:
    return f"PlanKl{day:%Y%m%d}.xml"


if __name__ == "__main__":
    # python3 api.py <school> <user> <password> [class] [course,course,...]: smoke test against the live API
    import asyncio
    import sys

    async def main() -> None:
        school, user, pw = sys.argv[1:4]
        async with aiohttp.ClientSession() as s:
            root = await fetch(s, school, user, pw, "Klassen.xml")
            assert root is not None
            cls = sys.argv[4] if len(sys.argv) > 4 else classes(root)[0]
            plan = parse_plan(root, cls, sys.argv[5].split(",") if len(sys.argv) > 5 else None)
            assert plan["lessons"], plan
            print(cls, plan["date"], plan["updated"], plan["info"])
            for les in plan["lessons"]:
                print(les)
            assert await fetch(s, school, user, pw, plan_file(date(2000, 1, 1))) is None
            try:
                await fetch(s, school, user, "wrong", "Klassen.xml")
                raise AssertionError("expected auth error")
            except VpMobilAuthError:
                pass
            print("ok")

    asyncio.run(main())
