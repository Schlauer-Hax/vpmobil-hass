# VpMobil (stundenplan24) for Home Assistant

Custom integration for Indiware VpMobil substitution plans on stundenplan24.de.

## Install
HACS → Custom repositories → this repo (Integration), or copy `custom_components/vpmobil` into `/config/custom_components/`. Restart, then *Settings → Devices & Services → Add → VpMobil*.

You need the school number plus the student login (usually `schueler`), then pick the class.

## Entities
Per class: `sensor.vpmobil_<class>_today` and `sensor.vpmobil_<class>_next_school_day`.

- State: number of changed or cancelled lessons (`unknown` if no plan has been published)
- Attributes: `date`, `updated`, `info` (additional information), `first_lesson`, `last_lesson`, `changes`, `lessons`

Oberstufe: pick your courses during setup or later under *Configure* (same list as "Unterricht auswählen" in the app; names are case-sensitive, `BIO2` ≠ `bio2`). Lessons without a course stay visible.

Updates every 15 minutes. Self-test of the API part: `python custom_components/vpmobil/api.py <school> <user> <password> [class]`.
