"""
Пайплайн после оплаты (docs/TODO.md п.4): расчёт карты -> текст толкования
от Claude -> PDF -> отправка документа в WhatsApp -> state="report_sent".

Вызывается из двух мест:
- payment_poller.check_pending_payments() — сразу после подтверждения оплаты;
- dialog_manager.handle_message() (ветка state=="paid") — если первая
  попытка упала (Claude/PDF/отправка), любое следующее сообщение
  пользователя запускает генерацию повторно. Так застрявший в "paid"
  диалог чинится без ручного вмешательства.

_GENERATING — примитивная защита от параллельного двойного запуска для
одного номера (поллер и входящее сообщение могут сработать одновременно).
Работает только в пределах одного процесса — при нескольких gunicorn-workers
глобальной защиты нет, но поллер и так должен жить в единственном
экземпляре (см. ENABLE_INPROCESS_PAYMENT_POLLER).
"""
import json
import logging
import os
import threading
from datetime import date, timedelta

from app.config import Config
from app.models import conversation_state, orders
from app.services import (
    claude_service,
    dasha,
    gift,
    jyotish,
    messaging,
    natal_chart,
    pdf_generator,
    tarot,
    transit_forecast,
    translator,
)

logger = logging.getLogger(__name__)

_GENERATING: set[str] = set()
_GENERATING_LOCK = threading.Lock()

REPORTS_DIR = os.path.join(os.path.dirname(Config.DATABASE_PATH), "reports")

CALENDAR_DAYS = 30

# Sprachen, in denen der Jyotish-Bericht wie auf der Website aus zwei Büchern
# entsteht (app/web/jyotish.py); der Name geht so an Claude
BOOK_LANGUAGES = {"de": "Deutsch", "ru": "Russisch", "uk": "Ukrainisch", "en": "Englisch"}


def jyotish_book_language(state: dict) -> str | None:
    """
    Sprachcode, wenn Kostprobe und Bericht aus den Büchern kommen; None = bisheriger
    Weg. Beide Bücher gehen vom Aszendenten aus, also nicht ohne Geburtszeit.
    """
    if state.get("birth_time") == "unbekannt":
        return None
    signal = translator.language_signal(state)
    if not signal:
        return "de"
    code = claude_service.detect_language_code(signal)
    return code if code in BOOK_LANGUAGES else None


def _book_reading(state: dict, houses: dict, lang: str) -> dict:
    """Die Angaben in der Form, in der die Website ein Horoskop speichert."""
    return {"lang": lang, "data": json.dumps({
        "houses": houses, "birth_date": state["birth_date"], "birth_time": state["birth_time"],
        "birth_place": state["birth_place"],
    })}


def jyotish_book_teaser(state: dict, houses: dict, lang: str) -> str:
    from app.web import jyotish as web_jyotish    # app.web braucht seinerseits dieses Modul

    return web_jyotish.chat_teaser(_book_reading(state, houses, lang), BOOK_LANGUAGES[lang], style=state.get("style"))


def _book_text(shown: dict) -> str:
    """Der Bericht als Text — Grundlage für Rückfragen (dritte Rolle)."""
    parts = [f"# {shown['title']}"]
    for part in shown["overview"]:
        parts.append("\n".join([f"## {part['heading']}", *part["paragraphs"]]))
    for theme in shown["themes"]:
        parts.append("\n".join([f"## {theme['heading']}", *theme["paragraphs"]]))
    parts.append("\n".join([*shown["now"], *shown["periods"]]))
    for section in shown["sections"]:
        lines = [f"## {section['heading']}", *section["facts"]]
        lines += [section[key] for key in ("translation", "for_you") if section.get(key)]
        parts.append("\n".join(lines))
    parts.append("\n".join(f"{a['planet']}: {a['start']}–{a['end']}, {a['mark']}" for a in shown["antardashas"]))
    return "\n\n".join(parts)


def _write_jyotish_book(pdf_path: str, state: dict, houses: dict, lang: str) -> str:
    """Derselbe Bericht wie auf der Website. Gibt ihn als Text zurück."""
    from app.web import jyotish as web_jyotish

    result = web_jyotish.make_report(
        _book_reading(state, houses, lang), BOOK_LANGUAGES[lang], pdf_path, style=state.get("style"))
    return _book_text(web_jyotish.present(result, lang))


# Angaben, die mit jedem Bericht in «Meine Bestellungen» bleiben
_ORDER_DATA = ("birth_date", "birth_time", "birth_place", "birth_lat", "birth_lon", "birth_tz", "style")


def _remember(phone: str, state: dict, service: str, pdf_path: str, context: str,
              calendar_end: str | None = None) -> None:
    """Nach der Zustellung. Ein Fehler hier darf die Zustellung nie kippen."""
    try:
        data = {key: state.get(key) for key in _ORDER_DATA} | {"report_calendar_end_date": calendar_end}
        if service == "numerology":
            data["full_name"] = state.get("full_name")
        conversation_state.update(phone, current_order=orders.add(phone, service, pdf_path, context, data))
    except Exception:
        conversation_state.update(phone, current_order=None)
        logger.exception("Bestellung konnte nicht gespeichert werden (%s)", phone)


def chosen_code(state: dict) -> str | None:
    """Kürzel der im Menü gewählten Sprache."""
    return next((code for code, name in BOOK_LANGUAGES.items() if name == state.get("language")), None)


def numerology_reading(state: dict) -> dict:
    """Die Angaben in der Form, in der die Website Zahlen speichert."""
    return {"service": "numerology", "lang": chosen_code(state) or "de", "data": json.dumps(
        {"name": state["full_name"], "birth_date": state["birth_date"]})}


def numerology_teaser(state: dict) -> str:
    from app.web import numerology as web_numerology    # app.web braucht seinerseits dieses Modul

    reading = numerology_reading(state)
    return web_numerology.teaser(reading, BOOK_LANGUAGES[reading["lang"]])


def _generate_and_send_numerology(phone: str, state: dict) -> bool:
    """Derselbe Bericht wie auf der Website."""
    from app.web import consult, numerology as web_numerology

    try:
        os.makedirs(REPORTS_DIR, exist_ok=True)
        pdf_path = os.path.join(REPORTS_DIR, f"report_{phone}.pdf")
        reading = numerology_reading(state)
        result = web_numerology.make_report(reading, BOOK_LANGUAGES[reading["lang"]], pdf_path)
        report_text = consult.context({**reading, "interpretation": json.dumps(result)})

        messaging.send_document(
            phone, pdf_path, "Numerologie.pdf",
            caption="Hier ist dein Bericht. 🌙 Hast du Fragen dazu, schreib sie mir einfach.",
        )
    except Exception:
        logger.exception("Numerologie-Pipeline fehlgeschlagen für %s", phone)
        try:
            messaging.send_text(
                phone,
                "Bei der Erstellung deines Berichts ist leider ein Fehler "
                "aufgetreten. Keine Sorge — deine Zahlung ist registriert. "
                "Schreib mir einfach eine beliebige Nachricht, dann versuche "
                "ich es sofort noch einmal.",
            )
        except Exception:
            logger.exception("Fehlerbenachrichtigung an %s fehlgeschlagen", phone)
        return False

    conversation_state.update(
        phone, state="report_sent", last_interpretation=report_text,
        post_report_chat_history=None, report_calendar_end_date=None,
    )
    _remember(phone, state, "numerology", pdf_path, report_text)
    logger.info("Numerologie-Bericht erfolgreich an %s gesendet.", phone)
    gift.offer(phone, pdf_path, report_text, "numerology", lang=chosen_code(state))
    return True


def compute_today_snapshot(state: dict, target_date: date | None = None) -> dict | None:
    """
    Liefert die 2-Stunden-Blöcke EINES Tages (siehe transit_forecast.
    build_monthly_calendar) für den Coach (dritte Rolle, dialog_manager.
    _handle_post_report_chat) — z.B. wenn der Kunde konkret nach "heute"
    fragt. Nur 1 Tag statt der vollen 30-Tage-Reichweite, damit das bei
    jeder Chat-Nachricht günstig genug ist. None bei Fehlern — der Coach
    antwortet dann ohne Tagesdetails, statt die Antwort zu blockieren.

    target_date — vom Aufrufer übergeben (siehe dialog_manager._now_in_berlin),
    NICHT hier per date.today() bestimmt: der Server läuft oft in UTC, das
    würde nachts (Berliner Zeit) ein falsches Kalenderdatum liefern.
    """
    try:
        chart = natal_chart.compute(state)
        calendar = transit_forecast.build_monthly_calendar(
            chart, state["birth_lat"], state["birth_lon"], state["birth_tz"],
            start_date=target_date or date.today(), days=1,
        )
        return calendar[0] if calendar else None
    except Exception:
        logger.exception("Tages-Snapshot fehlgeschlagen für Bericht-Chat")
        return None


def compute_jyotish_today_snapshot(state: dict, target_date: date | None = None) -> dict | None:
    """
    Jyotish-Pendant zu compute_today_snapshot() — liefert {"mahadasha",
    "antardasha", "effect"} für den Coach (dritte Rolle), wenn
    state["astro_method"] == "jyotish". None bei Fehlern oder außerhalb des
    berechneten Horizonts — der Coach antwortet dann ohne Tagesdetails.
    """
    try:
        chart = natal_chart.compute(state)
        moon_longitude = chart["positions"]["Moon"]["longitude"]
        birth_date = date.fromisoformat(state["birth_date"])
        current = dasha.compute_current_dasha(moon_longitude, birth_date, target_date or date.today())
        if current["mahadasha"] is None or current["antardasha"] is None:
            return None
        # Ein Bericht aus den Büchern mischt sich nicht mit den Deutungen der anderen Quelle
        effect = None if jyotish_book_language(state) else jyotish.get_dasha_effect(
            current["mahadasha"]["lord"], current["antardasha"]["lord"])
        return {"mahadasha": current["mahadasha"], "antardasha": current["antardasha"], "effect": effect}
    except Exception:
        logger.exception("Jyotish-Tages-Snapshot fehlgeschlagen für Bericht-Chat")
        return None


def _short_place(display_name: str) -> str:
    """
    Nominatim-display_name ist sehr lang ("Чернігів, Чернігівська міська
    громада, ..., 14000-14499, Україна") — für die Meta-Zeile im PDF nur
    Ort + Land behalten.
    """
    parts = [p.strip() for p in (display_name or "").split(",")]
    if len(parts) <= 2:
        return display_name or ""
    return f"{parts[0]}, {parts[-1]}"


def generate_and_send_report(phone: str) -> bool:
    """
    Полный цикл для одного оплатившего пользователя. Возвращает True при
    успехе. При ошибке пишет пользователю извинение, оставляет state="paid"
    (для повторной попытки при следующем сообщении) и возвращает False.
    """
    with _GENERATING_LOCK:
        if phone in _GENERATING:
            logger.info("Bericht für %s wird bereits generiert — übersprungen.", phone)
            return False
        _GENERATING.add(phone)

    try:
        return _generate_and_send(phone)
    finally:
        with _GENERATING_LOCK:
            _GENERATING.discard(phone)


def _generate_and_send(phone: str) -> bool:
    """
    Verzweigt nach der in Rolle 1 gewählten Methode (state["astro_method"],
    siehe claude_service.ASTRO_METHODS) — zwei unabhängige Pfade, keine
    Vermischung der Deutungen (siehe docs/TODO.md Punkt 10).
    """
    state = conversation_state.get_or_create(phone)
    if state.get("state") != "paid":
        logger.info("Kein Bericht für %s: Zustand ist '%s', nicht 'paid'.", phone, state.get("state"))
        return False

    if state.get("astro_method") == tarot.METHOD:
        return _generate_and_send_tarot(phone, state)
    if state.get("astro_method") == "jyotish":
        return _generate_and_send_jyotish(phone, state)
    if state.get("astro_method") == "numerology":
        return _generate_and_send_numerology(phone, state)
    return _generate_and_send_lal_kitab(phone, state)


def _generate_and_send_lal_kitab(phone: str, state: dict) -> bool:
    try:
        chart = natal_chart.compute(state)

        # 30-Tage-Kalender: Standort-Näherung = Geburtsort (siehe
        # transit_forecast.build_monthly_calendar-Docstring). Fehler hier
        # sind nicht fatal — der Bericht geht dann ohne Kalender raus.
        calendar = None
        highlights = None
        calendar_end_date = None
        try:
            calendar_start = date.today()
            calendar = transit_forecast.build_monthly_calendar(
                chart,
                state["birth_lat"],
                state["birth_lon"],
                state["birth_tz"],
                start_date=calendar_start,
                days=CALENDAR_DAYS,
            )
            highlights = transit_forecast.pick_highlights(calendar)
            calendar_end_date = calendar_start + timedelta(days=CALENDAR_DAYS - 1)
        except Exception:
            logger.exception(
                "Monatskalender-Berechnung fehlgeschlagen für %s — Bericht ohne Kalender", phone
            )

        interpretation = claude_service.generate_interpretation(
            state,
            chart["houses"],
            chart["findings"],
            rin_candidates=chart["rin_candidates"],
            house_activation=chart["house_activation"],
            calendar_highlights=highlights,
        )

        birth_date_display = date.fromisoformat(state["birth_date"]).strftime("%d.%m.%Y")
        birth_time_display = state["birth_time"]
        if chart["is_time_approximate"]:
            birth_time_display += " (~12:00)"

        os.makedirs(REPORTS_DIR, exist_ok=True)
        pdf_path = os.path.join(REPORTS_DIR, f"report_{phone}.pdf")
        pdf_generator.generate_report_pdf(
            pdf_path,
            {
                "date": birth_date_display,
                "time": birth_time_display,
                "place": _short_place(state["birth_place"]),
            },
            chart["houses"],
            chart["findings"],
            interpretation,
            calendar=calendar,
        )

        messaging.send_document(
            phone,
            pdf_path,
            "Lal-Kitab-Auswertung.pdf",
            caption="Hier ist deine persönliche Lal-Kitab-Auswertung. 🌙",
        )
    except Exception:
        logger.exception("Berichts-Pipeline fehlgeschlagen für %s", phone)
        try:
            messaging.send_text(
                phone,
                "Bei der Erstellung deines Berichts ist leider ein Fehler "
                "aufgetreten. Keine Sorge — deine Zahlung ist registriert. "
                "Schreib mir einfach eine beliebige Nachricht, dann versuche "
                "ich es sofort noch einmal.",
            )
        except Exception:
            logger.exception("Fehlerbenachrichtigung an %s fehlgeschlagen", phone)
        return False

    # last_interpretation: Grundlage für die Nachbetreuung (dritte Rolle,
    # siehe dialog_manager._handle_post_report_chat) — Rückfragen werden
    # gegen den TATSÄCHLICH gelesenen Text beantwortet statt neu interpretiert.
    conversation_state.update(
        phone, state="report_sent", last_interpretation=interpretation,
        post_report_chat_history=None,
        report_calendar_end_date=calendar_end_date.isoformat() if calendar_end_date else None,
    )
    _remember(phone, state, "lal_kitab", pdf_path, interpretation,
              calendar_end_date.isoformat() if calendar_end_date else None)
    logger.info("Bericht erfolgreich an %s gesendet.", phone)
    gift.offer(phone, pdf_path, interpretation, "lalkitab", lang=chosen_code(state))
    return True


def _write_jyotish_free(phone: str, pdf_path: str, state: dict, chart: dict):
    """
    Bisheriger Weg (ohne Geburtszeit oder in einer anderen Sprache): Claude schreibt
    den Bericht aus den Effekten je Planetenpaar. Gibt (Text, Ende des Zeitplans) zurück.
    """
    moon_longitude = chart["positions"]["Moon"]["longitude"]
    birth_date = date.fromisoformat(state["birth_date"])

    report_start = date.today()
    current = dasha.compute_current_dasha(moon_longitude, birth_date, report_start)
    mahadasha, antardasha = current["mahadasha"], current["antardasha"]
    if mahadasha is None or antardasha is None:
        raise ValueError("Dasha-Berechnung außerhalb des berechneten Horizonts")

    effect = jyotish.get_dasha_effect(mahadasha["lord"], antardasha["lord"])

    # 30-Tage-Zeitplan: Fehler hier sind nicht fatal — der Bericht geht
    # dann ohne Zeitplan-Tabelle raus (Analog zum Lal-Kitab-Kalender).
    segments = None
    calendar_end_date = None
    try:
        segments = dasha.compute_month_segments(
            moon_longitude, birth_date, start_date=report_start, days=CALENDAR_DAYS
        )
        calendar_end_date = report_start + timedelta(days=CALENDAR_DAYS - 1)
    except Exception:
        logger.exception(
            "Dasha-Monatsplan-Berechnung fehlgeschlagen für %s — Bericht ohne Zeitplan", phone
        )

    interpretation = claude_service.generate_jyotish_interpretation(
        state, chart["houses"], mahadasha, antardasha, effect, month_segments=segments,
    )

    birth_date_display = birth_date.strftime("%d.%m.%Y")
    birth_time_display = state["birth_time"]
    if chart["is_time_approximate"]:
        birth_time_display += " (~12:00)"

    pdf_generator.generate_jyotish_report_pdf(
        pdf_path,
        {
            "date": birth_date_display,
            "time": birth_time_display,
            "place": _short_place(state["birth_place"]),
        },
        interpretation,
        segments=segments,
        houses=chart["houses"],
        mahadashas=dasha.compute_mahadasha_sequence(moon_longitude, birth_date),
        antardashas=dasha.compute_antardasha_sequence(mahadasha),
        birth_date=birth_date,
        today=report_start,
    )
    return interpretation, calendar_end_date


def _generate_and_send_jyotish(phone: str, state: dict) -> bool:
    """
    Jyotish-Pendant zu _generate_and_send_lal_kitab() — eigener Pfad, siehe
    docs/TODO.md Punkt 10. Mit Geburtszeit und in einer der vier Sprachen der
    Website aus zwei Büchern, sonst _write_jyotish_free().
    """
    try:
        chart = natal_chart.compute(state)
        os.makedirs(REPORTS_DIR, exist_ok=True)
        pdf_path = os.path.join(REPORTS_DIR, f"report_{phone}.pdf")

        lang = jyotish_book_language(state)
        if lang:
            interpretation = _write_jyotish_book(pdf_path, state, chart["houses"], lang)
            calendar_end_date = date.today() + timedelta(days=CALENDAR_DAYS - 1)
        else:
            interpretation, calendar_end_date = _write_jyotish_free(phone, pdf_path, state, chart)

        messaging.send_document(
            phone,
            pdf_path,
            "Jyotish-Auswertung.pdf",
            caption="Hier ist deine persönliche Jyotish-Auswertung. 🌙",
        )
    except Exception:
        logger.exception("Jyotish-Berichts-Pipeline fehlgeschlagen für %s", phone)
        try:
            messaging.send_text(
                phone,
                "Bei der Erstellung deines Berichts ist leider ein Fehler "
                "aufgetreten. Keine Sorge — deine Zahlung ist registriert. "
                "Schreib mir einfach eine beliebige Nachricht, dann versuche "
                "ich es sofort noch einmal.",
            )
        except Exception:
            logger.exception("Fehlerbenachrichtigung an %s fehlgeschlagen", phone)
        return False

    conversation_state.update(
        phone, state="report_sent", last_interpretation=interpretation,
        post_report_chat_history=None,
        report_calendar_end_date=calendar_end_date.isoformat() if calendar_end_date else None,
    )
    _remember(phone, state, "jyotish", pdf_path, interpretation,
              calendar_end_date.isoformat() if calendar_end_date else None)
    logger.info("Jyotish-Bericht erfolgreich an %s gesendet.", phone)
    gift.offer(phone, pdf_path, interpretation, "jyotish", lang=chosen_code(state))
    return True


# Fester Text (kein Modelltext), geht übersetzt auf die erste Seite der Legung
TAROT_ABOUT = (
    "Quelle der Deutungen: A. E. Waite, „The Pictorial Key to the Tarot“ (1911), "
    "Karten gezeichnet von Pamela Colman Smith (1909). Die englischen Zitate im Anhang stehen wörtlich "
    "so im Buch, zugeordnet zu den Karten, die du selbst gemischt und gezogen hast. Die Deutung im "
    "ersten Teil, die Übersetzung und die Erklärungen hat eine KI geschrieben. Die Legung dient der Unterhaltung und "
    "Selbstreflexion, sie ist keine Vorhersage und ersetzt keine medizinische, rechtliche oder "
    "finanzielle Beratung."
)


def _tarot_text(question: str, spread: list, reading: dict) -> str:
    """Die Legung als Text — Grundlage für Rückfragen (dritte Rolle)."""
    parts = [f"# {reading['title']}", f"Frage: {question}"]
    parts += [f"{part['heading']}: {' '.join(part['paragraphs'])}" for part in tarot.overview_parts(reading)]
    for card, text in zip(spread, reading["cards"]):
        turned = " (umgekehrt)" if card["reversed"] else ""
        parts.append(
            f"## {card['number']}. {text['position_name']}: {text['card_name']}{turned}\n"
            f"{text['front']}\nBuch ({card['name']}): {card['meaning']}\n{text['translation']}\n{text['for_you']}"
        )
    parts.append(reading["summary"])
    return "\n\n".join(parts)


def _generate_and_send_tarot(phone: str, state: dict) -> bool:
    try:
        question = state.get("tarot_question") or ""
        spread = tarot.spread(json.loads(state["tarot_spread"]))
        reading = claude_service.generate_tarot_reading(state, question, spread)

        os.makedirs(REPORTS_DIR, exist_ok=True)
        pdf_path = os.path.join(REPORTS_DIR, f"report_{phone}.pdf")
        about = translator.localize(state, TAROT_ABOUT)
        pdf_generator.generate_tarot_report_pdf(pdf_path, question, spread, reading, about)

        messaging.send_document(
            phone, pdf_path, "Tarot-Legung.pdf",
            caption=(
                "Hier ist deine Tarot-Legung. 🌙 Hast du Fragen dazu, schreib sie mir einfach. "
                "Und für eine neue Frage an die Karten sag mir Bescheid."
            ),
        )
    except Exception:
        logger.exception("Tarot-Pipeline fehlgeschlagen für %s", phone)
        try:
            messaging.send_text(
                phone,
                "Bei der Erstellung deines Berichts ist leider ein Fehler "
                "aufgetreten. Keine Sorge — deine Zahlung ist registriert. "
                "Schreib mir einfach eine beliebige Nachricht, dann versuche "
                "ich es sofort noch einmal.",
            )
        except Exception:
            logger.exception("Fehlerbenachrichtigung an %s fehlgeschlagen", phone)
        return False

    conversation_state.update(
        phone, state="report_sent", last_interpretation=_tarot_text(question, spread, reading),
        post_report_chat_history=None, report_calendar_end_date=None,
    )
    _remember(phone, state, tarot.METHOD, pdf_path, _tarot_text(question, spread, reading))
    logger.info("Tarot-Legung erfolgreich an %s gesendet.", phone)
    gift.offer(phone, pdf_path, reading["summary"], "tarot", lang=chosen_code(state))
    return True
