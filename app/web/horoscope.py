"""
Horoskope auf der Website: Eingabe prüfen und Karte rechnen (für Lal Kitab und
Jyotish), dazu Kostprobe und Bericht für Lal Kitab — Rechnung, Text und PDF
sind dort dieselben wie im Bot. Jyotish: app/web/jyotish.py.

Die Astrologie-Module werden erst beim Aufruf importiert: Swiss Ephemeris und
WeasyPrint braucht der Seitenaufbau nicht.
"""
import json
import logging
import re
import threading
import time
from datetime import date

import markdown
from markupsafe import Markup

from app.services import chart_svg
from app.web import i18n

logger = logging.getLogger(__name__)

SERVICE = "lalkitab"
JYOTISH = "jyotish"
SERVICES = (SERVICE, JYOTISH)
TIME_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
TITLE_RE = re.compile(r"^\s*#\s+(.+?)\s*#*\s*$", re.MULTILINE)
EARLIEST_BIRTH = date(1900, 1, 1)
GEOCODE_PAUSE_SECONDS = 1.1     # Nutzungsregel von Nominatim: höchstens 1 Anfrage je Sekunde
_geocode_lock = threading.Lock()
_geocoded_at = 0.0


class InputError(ValueError):
    """Eingabe ungültig; args[0] ist der Schlüssel des Textes für den Kunden."""


def check_input(form, time_required: bool = False) -> dict:
    """Prüft, was ohne Ortssuche prüfbar ist."""
    try:
        birth = date.fromisoformat(form.get("birth_date", "").strip())
    except ValueError:
        raise InputError("error_birth_date")
    if not EARLIEST_BIRTH <= birth <= date.today():
        raise InputError("error_birth_date")
    if form.get("time_unknown"):
        # Ohne Uhrzeit ist der Aszendent geraten — darauf stützt sich Jyotish ganz
        if time_required:
            raise InputError("error_time_needed")
        birth_time = "unbekannt"
    else:
        birth_time = form.get("birth_time", "").strip()
        if not TIME_RE.match(birth_time):
            raise InputError("error_birth_time")
    place = " ".join(form.get("birth_place", "").split())
    if not 2 <= len(place) <= 200:
        raise InputError("error_place")
    return {"birth_date": birth.isoformat(), "birth_time": birth_time, "typed_place": place}


def _geocode(place: str) -> dict:
    global _geocoded_at
    from app.services import geocoding

    with _geocode_lock:
        time.sleep(max(0.0, _geocoded_at + GEOCODE_PAUSE_SECONDS - time.monotonic()))
        try:
            return geocoding.geocode_place(place)
        finally:
            _geocoded_at = time.monotonic()


def prepare(fields: dict) -> dict:
    """Löst den Ort auf und rechnet die Karte: die Daten, die zum Horoskop gespeichert werden."""
    try:
        geo = _geocode(fields["typed_place"])
    except ValueError:
        raise InputError("error_place_unknown")
    except Exception:
        logger.exception("Ortssuche fehlgeschlagen")
        raise InputError("error_geocoding")
    if not geo.get("tz_name"):
        raise InputError("error_place_unknown")
    data = {
        **fields, "birth_place": geo["display_name"], "birth_lat": geo["lat"],
        "birth_lon": geo["lon"], "birth_tz": geo["tz_name"],
    }
    try:
        from app.services import natal_chart

        data["houses"] = natal_chart.compute(data)["houses"]
    except Exception:
        logger.exception("Karte konnte nicht gerechnet werden")
        raise InputError("error_chart")
    return data


def data_of(reading: dict) -> dict:
    return json.loads(reading["data"])


def birth_day(data: dict) -> str:
    return date.fromisoformat(data["birth_date"]).strftime("%d.%m.%Y")


def drawing(houses: dict) -> Markup:
    return Markup(chart_svg.north_indian_chart_svg(
        houses, line_color="#e9b824", text_color="#f3ecd6", sign_color="#c9a24a",
        lagna_fill="rgba(233,184,36,0.14)",
    ))


def view(reading: dict, lang: str) -> dict:
    """Was die Seite ohne Sprachmodell zeigt: Angaben, Zeichnung, Positionen."""
    data = data_of(reading)
    unknown = data["birth_time"] == "unbekannt"
    rows = [
        {
            "glyph": chart_svg.PLANET_GLYPHS[name], "planet": i18n.planet_name(name, lang),
            "sign": i18n.sign_name(data["houses"][name]["sign_index"], lang),
            "degree": int(data["houses"][name]["degree"]), "house": data["houses"][name]["house"],
        }
        for name in chart_svg.PLANET_ORDER if name in data["houses"]
    ]
    return {
        "date": birth_day(data), "time": "" if unknown else data["birth_time"], "time_unknown": unknown,
        "place": data["birth_place"], "drawing": drawing(data["houses"]), "rows": rows,
    }


def _for_model(data: dict, language: str) -> dict:
    """Nur was für den Text nötig ist — keine Koordinaten."""
    from app.services import report_generator

    unknown = data["birth_time"] == "unbekannt"
    return {
        "birth_date": data["birth_date"],
        "birth_time": "unbekannt (gerechnet mit 12:00, Häuser unsicher)" if unknown else data["birth_time"],
        "birth_place": report_generator._short_place(data["birth_place"]),
        "language": language,
    }


def teaser(reading: dict, language: str) -> str:
    from app.services import claude_service, lal_kitab, natal_chart

    data = data_of(reading)
    chart = natal_chart.compute(data)
    return claude_service.generate_teaser(
        _for_model(data, language), chart["houses"], lal_kitab.pick_teaser_findings(chart["findings"]),
        on_website=True,
    )


def make_report(reading: dict, language: str, path: str) -> dict:
    """Rechnet Karte und Monatskalender, schreibt Text und PDF."""
    from app.services import claude_service, natal_chart, pdf_generator, report_generator, transit_forecast

    data = data_of(reading)
    chart = natal_chart.compute(data)
    model_data = _for_model(data, language)
    calendar = highlights = None
    try:
        calendar = transit_forecast.build_monthly_calendar(
            chart, data["birth_lat"], data["birth_lon"], data["birth_tz"],
            start_date=date.today(), days=report_generator.CALENDAR_DAYS,
        )
        highlights = transit_forecast.pick_highlights(calendar)
    except Exception:
        # wie im Bot: der Bericht ist auch ohne Kalender etwas wert
        logger.exception("Monatskalender fehlgeschlagen (%s)", reading["id"])
    text = claude_service.generate_interpretation(
        model_data, chart["houses"], chart["findings"], rin_candidates=chart["rin_candidates"],
        house_activation=chart["house_activation"], calendar_highlights=highlights,
    )
    if not text.strip():
        raise ValueError("leere Antwort des Sprachmodells")
    meta = {
        "date": birth_day(data),
        "time": data["birth_time"] + (" (~12:00)" if chart["is_time_approximate"] else ""),
        "place": model_data["birth_place"],
    }
    pdf_generator.generate_report_pdf(path, meta, chart["houses"], chart["findings"], text, calendar=calendar)
    return {"markdown": text}


def report_parts(text: str) -> tuple[str, Markup]:
    """Überschrift und HTML des Berichts. "<" aus dem Modelltext wird nie zu HTML."""
    match = TITLE_RE.search(text)
    title = ""
    if match:
        title, text = match.group(1), text[: match.start()] + text[match.end():]
    html = markdown.markdown(text.replace("<", "&lt;"), extensions=["tables", "sane_lists"])
    return title, Markup(html)
