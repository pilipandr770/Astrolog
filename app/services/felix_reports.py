"""
Gleiche Berechnung wie report_generator.py, aber ohne Messenger: Das Ergebnis
(Text + PDF) geht an den Aufrufer zurück. Genutzt von der internen Felix-API
(app/routes/felix_api.py). Die bestehenden WhatsApp-/Telegram-Pfade bleiben
unverändert.

Kontakt-Schlüssel in conversation_state: "felix:<ref>" — kollidiert nie mit
Telefonnummern ("49…") oder Telegram ("tg:…").
"""
import json
import logging
import os
import re
from datetime import date, datetime, timedelta

from app.models import conversation_state
from app.services import (
    claude_service,
    dasha,
    geocoding,
    jyotish,
    natal_chart,
    pdf_generator,
    report_generator,
    transit_forecast,
)

logger = logging.getLogger(__name__)

REF_RE = re.compile(r"^[A-Za-z0-9_-]{8,64}$")
METHODS = ("lal_kitab", "jyotish")
TIME_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
MAX_SAMPLE = 400
MAX_QUESTION = 1500
MAX_HISTORY_TURNS = 8


class InputError(ValueError):
    """Eingabe ungültig — Text darf dem Kunden angezeigt werden."""


def key_for(ref: str) -> str:
    if not REF_RE.match(ref or ""):
        raise InputError("Ungültige Referenz.")
    return f"felix:{ref}"


def pdf_path(ref: str) -> str:
    key_for(ref)
    return os.path.join(os.path.dirname(report_generator.REPORTS_DIR), "felix_reports", f"{ref}.pdf")


def parse_birth(data: dict) -> dict:
    """Prüft die Geburtsdaten und löst den Ort auf. Gibt state-Felder zurück."""
    try:
        birth = date.fromisoformat(str(data.get("birth_date", "")))
    except ValueError:
        raise InputError("Das Geburtsdatum ist ungültig (Format JJJJ-MM-TT).")
    if not date(1900, 1, 1) <= birth <= date.today():
        raise InputError("Das Geburtsdatum muss zwischen 1900 und heute liegen.")
    time_str = str(data.get("birth_time", "") or "unbekannt").strip()
    if time_str != "unbekannt" and not TIME_RE.match(time_str):
        raise InputError("Die Geburtszeit ist ungültig (Format HH:MM oder leer, wenn unbekannt).")
    place = str(data.get("birth_place", "")).strip()[:200]
    if len(place) < 2:
        raise InputError("Bitte den Geburtsort angeben.")
    try:
        geo = geocoding.geocode_place(place)
    except ValueError:
        raise InputError("Den Geburtsort habe ich nicht gefunden. Bitte Stadt und Land angeben.")
    except Exception:
        logger.exception("Geocoding fehlgeschlagen")
        raise RuntimeError("Die Ortssuche ist gerade nicht erreichbar.")
    if not geo.get("tz_name"):
        raise InputError("Für diesen Ort konnte keine Zeitzone bestimmt werden.")
    return {
        "birth_date": birth.isoformat(), "birth_time": time_str, "birth_place": geo["display_name"],
        "birth_lat": geo["lat"], "birth_lon": geo["lon"], "birth_tz": geo["tz_name"],
    }


def _berlin_now() -> datetime:
    from app.services.dialog_manager import _now_in_berlin
    return _now_in_berlin()


# Von der Felix-Website wählbare Sprachen (Code -> Name für Claude). Unbekannter Code = automatisch.
LANGUAGE_NAMES = {"de": "Deutsch", "en": "Englisch", "ru": "Russisch", "uk": "Ukrainisch", "pl": "Polnisch",
                  "tr": "Türkisch", "fr": "Französisch", "es": "Spanisch", "it": "Italienisch"}


def build(ref: str, data: dict) -> dict:
    """Rechnet Karte, Text und PDF. Gibt {interpretation, pdf_path, calendar_end_date, place} zurück."""
    key = key_for(ref)
    method = data.get("method")
    if method not in METHODS:
        raise InputError("Unbekannte Methode.")
    fields = parse_birth(data)
    style = data.get("style") if data.get("style") in claude_service.STYLE_PRESETS else None
    sample = str(data.get("language_sample", "")).strip()[:MAX_SAMPLE] or None
    language = LANGUAGE_NAMES.get(str(data.get("language") or "").strip().lower())  # None = nach Textprobe
    conversation_state.get_or_create(key)
    conversation_state.update(key, state="paid", paid=1, astro_method=method, style=style,
                              language_sample=sample, language=language, **fields)
    state = conversation_state.get_or_create(key)
    chart = natal_chart.compute(state)
    birth_date = date.fromisoformat(state["birth_date"])
    time_display = state["birth_time"] + (" (~12:00)" if chart["is_time_approximate"] else "")
    meta = {"date": birth_date.strftime("%d.%m.%Y"), "time": time_display,
            "place": report_generator._short_place(state["birth_place"])}
    start = date.today()
    end = None
    out = pdf_path(ref)
    os.makedirs(os.path.dirname(out), exist_ok=True)

    if method == "jyotish":
        moon = chart["positions"]["Moon"]["longitude"]
        current = dasha.compute_current_dasha(moon, birth_date, start)
        maha, antar = current["mahadasha"], current["antardasha"]
        if maha is None or antar is None:
            raise InputError("Für dieses Geburtsdatum ist keine Periodenberechnung möglich.")
        effect = jyotish.get_dasha_effect(maha["lord"], antar["lord"])
        segments = None
        try:
            segments = dasha.compute_month_segments(moon, birth_date, start_date=start,
                                                    days=report_generator.CALENDAR_DAYS)
            end = start + timedelta(days=report_generator.CALENDAR_DAYS - 1)
        except Exception:
            logger.exception("Dasha-Monatsplan fehlgeschlagen (%s)", ref)
        text = claude_service.generate_jyotish_interpretation(
            state, chart["houses"], maha, antar, effect, month_segments=segments)
        pdf_generator.generate_jyotish_report_pdf(
            out, meta, text, segments=segments, houses=chart["houses"],
            mahadashas=dasha.compute_mahadasha_sequence(moon, birth_date),
            antardashas=dasha.compute_antardasha_sequence(maha), birth_date=birth_date, today=start)
    else:
        calendar = highlights = None
        try:
            calendar = transit_forecast.build_monthly_calendar(
                chart, state["birth_lat"], state["birth_lon"], state["birth_tz"],
                start_date=start, days=report_generator.CALENDAR_DAYS)
            highlights = transit_forecast.pick_highlights(calendar)
            end = start + timedelta(days=report_generator.CALENDAR_DAYS - 1)
        except Exception:
            logger.exception("Monatskalender fehlgeschlagen (%s)", ref)
        text = claude_service.generate_interpretation(
            state, chart["houses"], chart["findings"], rin_candidates=chart["rin_candidates"],
            house_activation=chart["house_activation"], calendar_highlights=highlights)
        pdf_generator.generate_report_pdf(out, meta, chart["houses"], chart["findings"], text,
                                          calendar=calendar)

    conversation_state.update(key, state="report_sent", last_interpretation=text,
                              post_report_chat_history=None,
                              report_calendar_end_date=end.isoformat() if end else None)
    return {"interpretation": text, "pdf_path": out,
            "calendar_end_date": end.isoformat() if end else None, "place": meta["place"]}


def erase(ref: str) -> None:
    """Löscht Geburtsdaten, Bericht und PDF zu dieser Referenz (Kundenwunsch oder Aufbewahrungsfrist)."""
    key = key_for(ref)
    from app.db import get_connection
    conn = get_connection()
    conn.execute("DELETE FROM conversations WHERE phone = ?", (key,))
    conn.commit()
    conn.close()
    try:
        os.remove(pdf_path(ref))
    except FileNotFoundError:
        pass


def ask(ref: str, message: str, language_sample: str | None = None) -> str:
    """Coach-Antwort auf eine Rückfrage zum bereits erstellten Bericht."""
    key = key_for(ref)
    message = (message or "").strip()[:MAX_QUESTION]
    if not message:
        raise InputError("Bitte eine Frage eingeben.")
    state = conversation_state.get_or_create(key)
    if state.get("state") != "report_sent" or not state.get("last_interpretation"):
        raise InputError("Zu dieser Referenz gibt es noch keinen Bericht.")
    history = json.loads(state.get("post_report_chat_history") or "[]")
    # Die Sprache folgt der aktuellen Nachricht des Kunden; sehr kurze Texte ("ok") ändern sie nicht.
    if len(message) >= 15:
        state = dict(state, language_sample=message[:MAX_SAMPLE])
    now = _berlin_now()
    snap = dash = None
    if state.get("astro_method") == "jyotish":
        dash = report_generator.compute_jyotish_today_snapshot(state, target_date=now.date())
    else:
        snap = report_generator.compute_today_snapshot(state, target_date=now.date())
    reply, _renew = claude_service.generate_post_report_reply(
        state, state["last_interpretation"], history, message,
        calendar_end_date=state.get("report_calendar_end_date"),
        now_str=now.strftime("%d.%m.%Y %H:%M Uhr (Europe/Berlin)"),
        today_snapshot=snap, today_dasha=dash)
    reply = reply or "Magst du deine Frage etwas genauer beschreiben?"
    history = (history + [{"role": "user", "content": message},
                          {"role": "assistant", "content": reply}])[-(MAX_HISTORY_TURNS * 2):]
    conversation_state.update(key, post_report_chat_history=json.dumps(history))
    return reply
