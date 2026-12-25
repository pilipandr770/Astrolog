"""
Диалоговая state machine: new/sales_chat -> awaiting_date -> awaiting_time ->
awaiting_place -> awaiting_style -> awaiting_payment -> paid -> report_sent.

new/sales_chat: freies Verkaufsgespräch (siehe _handle_sales_chat) — Claude
beantwortet Fragen, erklärt ehrlich Berechnung vs. Interpretation, und
entscheidet selbst (über das start_intake-Tool, siehe claude_service.py),
wann der Nutzer bereit für die strukturierte Datenerfassung ist. Erst danach
beginnt der feste State machine-Teil (Datum/Zeit/Ort/Stil) unverändert.

Переход awaiting_payment -> paid отслеживается через опрос Stripe (см.
app/services/payment_poller.py), а не через вебхук — сервер разворачивается
на VPS без публичного HTTPS-адреса. Переход paid -> report_sent (генерация
отчёта) — см. docs/TODO.md, пункт 4, ещё предстоит подключить. Этот модуль
отвечает только за сбор данных рождения, стиля/языка и создание ссылки на
оплату.

Язык и стиль тизера/отчёта (см. claude_service.py):
- Диалог сбора данных (даты/время/место, ошибки) остаётся на немецком —
  сознательно не переводим, см. обсуждение в чате.
- Сам гороскоп (тизер, полный отчёт, PDF) адаптируется под язык, на
  котором пишет пользователь — определяет это сам Claude по переданному
  сигналу (language_hint от Whisper для голосовых, иначе language_sample —
  текст первого сообщения пользователя).
- Стиль (шутливый/деловой/тёплый/романтичный) пользователь выбирает сам
  после указания места рождения (_handle_style()).
"""
import json
import logging
import re
import threading
from datetime import date, datetime
from zoneinfo import ZoneInfo

from app.config import Config
from app.models import conversation_state
from app.services import (
    claude_service,
    dasha,
    evolution_api,
    geocoding,
    jyotish,
    message_parser,
    messaging,
    natal_chart,
    report_generator,
    stripe_service,
    tarot,
    telegram_api,
    translator,
    whisper_service,
)

logger = logging.getLogger(__name__)

RESET_WORDS = {"neu", "neustart", "reset", "von vorne", "заново", "начать заново"}

# Feste Reihenfolge für das nummerierte Stil-Menü (siehe _style_menu_text()) —
# entspricht der Einfügereihenfolge in claude_service.STYLE_PRESETS, aber
# explizit gehalten, damit die Nummerierung nicht von Dict-Details abhängt.
_STYLE_ORDER = ["warm", "humorous", "business", "romantic"]

# Begrenzt das gespeicherte Verkaufsgespräch (siehe _handle_sales_chat) auf die
# letzten N Turns (1 Turn = 1 User- + 1 Assistant-Nachricht) — verhindert
# unbegrenztes Token-Wachstum bei sehr gesprächigen Interessenten.
MAX_SALES_HISTORY_TURNS = 8

# Dasselbe für die Nachbetreuung nach Berichtsversand (siehe
# _handle_post_report_chat).
MAX_POST_REPORT_HISTORY_TURNS = 8

# Feste Referenz-Zeitzone für "jetzt" im Coach-Chat (siehe _handle_post_report_chat)
# — bewusst NICHT die Server-Zeitzone (VPS läuft oft in UTC) und NICHT die
# Geburtsort-Zeitzone des Kunden, sondern Berlin als Standard-Bezugszeitzone
# des Produkts (siehe auch die deutsche Standardsprache in claude_service.py).
BERLIN_TZ = ZoneInfo("Europe/Berlin")

TAROT_BUTTONS = [("🔀 Karten mischen", "tarot:shuffle"), ("✋ Karten ziehen", "tarot:draw")]
# Antworten ohne Knopf (WhatsApp: Zahl; sonst auch ein Wort, auch aus Sprachnachrichten)
_SHUFFLE_WORDS = {"1", "mischen", "misch", "shuffle", "перемешать", "перемешай", "перемішати", "перемішай"}
_DRAW_WORDS = {"2", "ziehen", "zieh", "draw", "вытянуть", "вытяни", "тяни", "витягнути", "витягни", "тягни"}

# EU AI Act Art. 50: spätestens beim ersten Kontakt sagen, dass hier eine KI
# antwortet. Fester Text aus dem Code, damit das Modell ihn nicht weglassen kann.
AI_NOTICE = (
    "ℹ️ Hinweis: Du schreibst hier mit einem KI-Assistenten, nicht mit einem Menschen. "
    "Die Auswertungen entstehen mit KI auf Grundlage klassischer Quellenwerke und dienen "
    "der Unterhaltung und Selbstreflexion."
)


def _now_in_berlin() -> datetime:
    return datetime.now(BERLIN_TZ)


# Ein Lock pro Telefonnummer — verhindert, dass derselbe Kontakt gleichzeitig
# vom Live-Webhook-Pfad UND vom Nachhol-Sync (app/services/catchup.py, siehe
# Chat-Diskussion zu verpassten Nachrichten bei Verbindungsabbrüchen)
# verarbeitet wird. Ohne das könnten beide Pfade denselben Checkpoint-Stand
# lesen, bevor der jeweils andere ihn aktualisiert hat, und dieselbe
# Nachricht doppelt beantworten.
_PHONE_LOCKS: dict[str, threading.Lock] = {}
_PHONE_LOCKS_GUARD = threading.Lock()


def _lock_for(phone: str) -> threading.Lock:
    with _PHONE_LOCKS_GUARD:
        return _PHONE_LOCKS.setdefault(phone, threading.Lock())


def handle_message(phone: str, message: dict) -> None:
    with _lock_for(phone):
        _handle_message_locked(phone, message)


def _mark_processed(phone: str, message_id: str | None, timestamp: int | None) -> None:
    """
    Checkpoint für den Nachhol-Sync (siehe app/services/catchup.py) — wird
    nach JEDEM Verarbeitungsversuch gesetzt, auch wenn dieser intern
    fehlgeschlagen ist (z.B. Whisper-Fehler in _extract_text), da der Nutzer
    in solchen Fällen bereits eine Fehlermeldung erhalten hat und der
    Nachhol-Sync sonst denselben Fehler endlos wiederholen würde.
    """
    if message_id:
        conversation_state.update(
            phone, last_processed_message_id=message_id, last_processed_message_ts=timestamp,
        )


def _handle_message_locked(phone: str, message: dict) -> None:
    message_id = message.get("message_id")
    timestamp = message.get("timestamp")

    state = conversation_state.get_or_create(phone)
    if message_id and message_id == state.get("last_processed_message_id"):
        # Doppelte Zustellung (erneuter Webhook, oder knappe Überschneidung
        # mit dem Nachhol-Sync) — nicht nochmal beantworten.
        logger.info("Nachricht %s für %s bereits verarbeitet — übersprungen.", message_id, phone)
        return

    text = _extract_text(phone, message)
    if text is None:
        _mark_processed(phone, message_id, timestamp)
        return  # ошибка транскрипции уже сообщена пользователю в _extract_text

    if text.strip().lower() in RESET_WORDS and state["state"] != "new":
        conversation_state.update(
            phone,
            state="new",
            birth_date=None,
            birth_time=None,
            birth_place=None,
            birth_lat=None,
            birth_lon=None,
            birth_tz=None,
            style=None,
            astro_method=None,
            paid=0,
            stripe_session_id=None,
            sales_chat_history=None,
            last_interpretation=None,
            post_report_chat_history=None,
            tarot_question=None,
            tarot_deck=None,
            tarot_spread=None,
        )
        state = conversation_state.get_or_create(phone)

    is_button = message["type"] == "button"
    if not is_button:
        _capture_language_signal(phone, state, text)
    _show_ai_notice_once(phone, state)

    current = state["state"]

    if is_button and current not in ("awaiting_draw", "awaiting_payment"):
        pass  # alter Knopf, z. B. nach Abschluss der Legung
    elif current == "awaiting_question":
        _handle_tarot_question(phone, text)
    elif current == "awaiting_draw":
        _handle_tarot_draw(phone, text, state)
    elif current in ("new", "sales_chat"):
        _handle_sales_chat(phone, text, state)
    elif current == "awaiting_date":
        _handle_date(phone, text)
    elif current == "awaiting_time":
        _handle_time(phone, text)
    elif current == "awaiting_place":
        _handle_place(phone, text)
    elif current == "awaiting_style":
        _handle_style(phone, text, state)
    elif current == "awaiting_payment":
        _remind_payment(phone, state)
    elif current == "paid":
        # Zustand "paid" bedeutet: bezahlt, aber der Bericht wurde noch nicht
        # (erfolgreich) zugestellt — z.B. weil die erste Generierung im
        # Poller fehlgeschlagen ist. Jede Nachricht triggert einen neuen
        # Versuch (report_generator schützt selbst vor Doppel-Läufen).
        messaging.send_text(
            phone,
            "Danke für deine Zahlung! Dein Bericht wird gerade erstellt — "
            "das dauert nur ein paar Minuten.",
        )
        report_generator.generate_and_send_report(phone)
    elif current == "report_sent":
        _handle_post_report_chat(phone, text, state)
    else:
        logger.warning("Unbekannter Zustand '%s' für %s", current, phone)
        _handle_sales_chat(phone, text, state)

    _mark_processed(phone, message_id, timestamp)


def _show_ai_notice_once(phone: str, state: dict) -> None:
    if state.get("ai_notice_at"):
        return
    try:
        messaging.send_text(phone, AI_NOTICE)
    except Exception:
        # Nicht als gezeigt markieren — der nächste Kontakt versucht es erneut.
        logger.exception("KI-Hinweis an %s konnte nicht gesendet werden", phone)
        return
    conversation_state.update(phone, ai_notice_at=_now_in_berlin().isoformat(timespec="seconds"))


def _extract_text(phone: str, message: dict) -> str | None:
    if message["type"] in ("text", "button"):
        return message["content"]

    if message["type"] == "audio":
        try:
            if "file_id" in message:
                # Telegram: Datei ist unverschlüsselt direkt abrufbar, kein
                # Entschlüsseln nötig (siehe telegram_api.get_file_download_url).
                media_url = telegram_api.get_file_download_url(message["file_id"])
                result = whisper_service.transcribe_from_url(media_url)
            else:
                # WhatsApp: die Webhook-URL ist E2E-verschlüsselt und direkt
                # unbrauchbar — das entschlüsselte Audio liefert nur
                # Evolution selbst (siehe evolution_api.get_media_base64).
                media = evolution_api.get_media_base64(message["message_key"])
                result = whisper_service.transcribe_from_base64(
                    media["base64"], media.get("mimetype")
                )
        except Exception:
            logger.exception("Whisper-Transkription fehlgeschlagen für %s", phone)
            messaging.send_text(
                phone,
                "Ich konnte deine Sprachnachricht leider nicht verstehen. "
                "Kannst du es bitte als Text senden?",
            )
            return None

        if result.get("language"):
            # Von Whisper explizit erkannt — zuverlässiger als eine
            # Textprobe, deshalb wird sie hier bevorzugt gespeichert.
            conversation_state.update(phone, language_hint=result["language"])
        return result["text"]

    return None


def _capture_language_signal(phone: str, state: dict, text: str) -> None:
    """
    Speichert eine Textprobe als Sprachsignal für claude_service.
    _language_directive() und translator.localize(). Die Sprache folgt der
    LETZTEN aussagekräftigen Nachricht des Kunden (mindestens drei Wörter mit
    Buchstaben) — so passt sich der Bot an, wenn jemand die Sprache wechselt.
    Kurze Antworten wie ein Datum, eine Uhrzeit, eine Zahl oder ein Ortsname
    ändern das Signal nicht. Eine neue Textprobe ersetzt auch einen älteren
    Whisper-Hinweis (Whisper setzt ihn bei der nächsten Sprachnachricht neu).
    """
    words = [w for w in (text or "").split() if any(ch.isalpha() for ch in w)]
    if len(words) >= 3:
        sample = text.strip()[:200]
        if sample != state.get("language_sample") or state.get("language_hint"):
            conversation_state.update(phone, language_sample=sample, language_hint=None)
        return
    if state.get("language_hint") or state.get("language_sample"):
        return
    if text and text.strip():
        conversation_state.update(phone, language_sample=text.strip()[:200])


def _handle_sales_chat(phone: str, text: str, state: dict) -> None:
    """
    Freies Verkaufsgespräch vor der Datenerfassung — ersetzt die frühere feste
    Begrüßungsnachricht. Claude beantwortet Fragen ehrlich, erklärt den Service
    und ruft selbst (via claude_service.START_INTAKE_TOOL) den Wechsel in die
    strukturierte Erfassung aus, sobald der Nutzer bereit wirkt.
    """
    history = json.loads(state.get("sales_chat_history") or "[]")

    try:
        reply_text, ready, method = claude_service.generate_sales_reply(state, history, text)
    except Exception:
        logger.exception("Sales-Chat-Antwort fehlgeschlagen für %s", phone)
        messaging.send_text(
            phone,
            "Entschuldige, gerade gab es ein technisches Problem. Kannst du "
            "das bitte noch einmal schreiben?",
        )
        return

    if not reply_text:
        # Sollte durch den Prompt praktisch nie vorkommen, aber eine leere
        # WhatsApp-Nachricht wäre verwirrend — lieber eine Rückfrage senden.
        reply_text = translator.localize(
            conversation_state.get_or_create(phone),
            "Magst du mir noch etwas mehr erzählen, was dich interessiert?",
        )

    history = history + [
        {"role": "user", "content": text},
        {"role": "assistant", "content": reply_text},
    ]
    history = history[-(MAX_SALES_HISTORY_TURNS * 2):]

    if ready and method == tarot.METHOD:
        conversation_state.update(
            phone, state="awaiting_question", sales_chat_history=None, astro_method=method
        )
        messaging.send_text(phone, reply_text, localize=False)
        _ask_tarot_question(phone)
    elif ready:
        conversation_state.update(
            phone, state="awaiting_date", sales_chat_history=None, astro_method=method
        )
        messaging.send_text(phone, reply_text, localize=False)
        messaging.send_text(
            phone,
            "Bitte sende mir dein Geburtsdatum, z. B. 15.05.1990. 🎙 Du kannst "
            "mir übrigens auch eine Sprachnachricht schicken.",
        )
    else:
        conversation_state.update(
            phone, state="sales_chat", sales_chat_history=json.dumps(history)
        )
        messaging.send_text(phone, reply_text, localize=False)


def _handle_post_report_chat(phone: str, text: str, state: dict) -> None:
    """
    Dritte Rolle (siehe claude_service._post_report_system_prompt): Astrologe
    & Coach, der nach Berichtsversand Rückfragen beantwortet und beim
    Anwenden der Ergebnisse hilft. Aktiv im Zustand "report_sent".
    """
    history = json.loads(state.get("post_report_chat_history") or "[]")
    report_context = state.get("last_interpretation") or (
        "(Kein gespeicherter Berichtstext vorhanden — antworte allgemein und "
        "verweise bei Bedarf darauf, dass der Kunde Ausschnitte aus seinem "
        "PDF zitieren kann.)"
    )
    # Feste Referenz "jetzt" in Berliner Zeit (nicht Server-UTC) — sowohl für
    # das Kalenderdatum des Snapshots als auch für Datum+Uhrzeit im Prompt.
    now = _now_in_berlin()
    # Konkrete Daten für HEUTE (nicht nur die Monats-Zusammenfassung) — macht
    # Antworten auf "wie steht es gerade für mich?" spürbar persönlicher.
    # Verzweigt nach der gewählten Methode (siehe claude_service.ASTRO_METHODS);
    # Fehler hier blockieren die Antwort NICHT.
    today_snapshot = None
    today_dasha = None
    if state.get("astro_method") == "jyotish":
        today_dasha = report_generator.compute_jyotish_today_snapshot(state, target_date=now.date())
    elif state.get("astro_method") != tarot.METHOD:
        today_snapshot = report_generator.compute_today_snapshot(state, target_date=now.date())

    try:
        reply_text, renew = claude_service.generate_post_report_reply(
            state,
            report_context,
            history,
            text,
            calendar_end_date=state.get("report_calendar_end_date"),
            now_str=now.strftime("%d.%m.%Y %H:%M Uhr (Europe/Berlin)"),
            today_snapshot=today_snapshot,
            today_dasha=today_dasha,
        )
    except Exception:
        logger.exception("Nachbetreuungs-Antwort fehlgeschlagen für %s", phone)
        messaging.send_text(
            phone,
            "Entschuldige, gerade gab es ein technisches Problem. Kannst du "
            "deine Frage bitte noch einmal schreiben?",
        )
        return

    if not reply_text:
        reply_text = translator.localize(
            conversation_state.get_or_create(phone), "Magst du deine Frage etwas genauer beschreiben?"
        )

    history = history + [
        {"role": "user", "content": text},
        {"role": "assistant", "content": reply_text},
    ]
    history = history[-(MAX_POST_REPORT_HISTORY_TURNS * 2):]

    if renew:
        messaging.send_text(phone, reply_text, localize=False)
        _handle_renewal(phone, state)
    else:
        conversation_state.update(phone, post_report_chat_history=json.dumps(history))
        messaging.send_text(phone, reply_text, localize=False)


def _handle_renewal(phone: str, state: dict) -> None:
    """
    Kundenbindung (siehe claude_service._post_report_system_prompt): der
    Kunde hat einer neuen Monats-Auswertung zugestimmt. Geburtsdaten/Stil
    bleiben erhalten (kein erneutes Abfragen) — nur die zahlungs- und
    berichtsbezogenen Felder werden zurückgesetzt, dann direkt ein neuer
    Zahlungslink verschickt (kein neuer Teaser, der Kunde kennt den Service
    bereits).
    """
    if state.get("astro_method") == tarot.METHOD:
        conversation_state.update(
            phone, state="awaiting_question", paid=0, stripe_session_id=None,
            tarot_question=None, tarot_deck=None, tarot_spread=None,
            last_interpretation=None, post_report_chat_history=None,
        )
        _ask_tarot_question(phone)
        return

    conversation_state.update(
        phone,
        state="awaiting_payment",
        paid=0,
        stripe_session_id=None,
        last_interpretation=None,
        post_report_chat_history=None,
        report_calendar_end_date=None,
    )
    state = conversation_state.get_or_create(phone)
    _send_payment_link(phone, state, with_summary=True)


def _handle_date(phone: str, text: str) -> None:
    parsed = message_parser.parse_birth_date(text)
    if parsed is None:
        messaging.send_text(
            phone,
            "Entschuldigung, das Datum konnte ich nicht erkennen. "
            "Bitte sende es z. B. so: 15.05.1990 oder '15. Mai 1990'.",
        )
        return

    conversation_state.update(phone, birth_date=parsed.isoformat(), state="awaiting_time")
    messaging.send_text(
        phone,
        f"Danke! Geburtsdatum notiert: {parsed.strftime('%d.%m.%Y')}.\n\n"
        "Jetzt brauche ich deine Geburtszeit, z. B. 14:30. Falls du sie nicht "
        "genau weißt, schreib einfach 'weiß nicht'.",
    )


def _handle_time(phone: str, text: str) -> None:
    parsed = message_parser.parse_birth_time(text)
    if parsed is None:
        messaging.send_text(
            phone,
            "Ich konnte die Uhrzeit nicht erkennen. Bitte sende sie z. B. so: "
            "14:30, oder schreibe 'weiß nicht', falls du sie nicht kennst.",
        )
        return

    if parsed == "unknown":
        birth_time_value = "unbekannt"
    else:
        hour, minute = parsed
        birth_time_value = f"{hour:02d}:{minute:02d}"

    conversation_state.update(phone, birth_time=birth_time_value, state="awaiting_place")
    messaging.send_text(
        phone,
        "Perfekt. Zum Schluss: In welcher Stadt (und welchem Land) bist du "
        "geboren? (z. B. 'Frankfurt am Main, Deutschland')",
    )


def _handle_place(phone: str, text: str) -> None:
    try:
        geo = geocoding.geocode_place(text)
    except ValueError:
        messaging.send_text(
            phone,
            f"Ich konnte den Ort '{text.strip()}' leider nicht finden. "
            "Bitte versuche es genauer, z. B. 'Berlin, Deutschland'.",
        )
        return
    except Exception:
        logger.exception("Geocoding fehlgeschlagen für %s", phone)
        messaging.send_text(
            phone,
            "Bei der Suche nach deinem Geburtsort ist ein Fehler aufgetreten. "
            "Bitte versuche es gleich noch einmal.",
        )
        return

    conversation_state.update(
        phone,
        birth_place=geo["display_name"],
        birth_lat=geo["lat"],
        birth_lon=geo["lon"],
        birth_tz=geo["tz_name"],
        state="awaiting_style",
    )
    messaging.send_text(phone, _style_menu_text())


def _style_menu_text() -> str:
    lines = ["Für wen ist diese Auswertung gedacht? Wähle einen Stil, indem du die Zahl schickst:"]
    for number, key in enumerate(_STYLE_ORDER, start=1):
        label = claude_service.STYLE_PRESETS[key]["label"]
        default_note = " (Standard)" if key == claude_service.DEFAULT_STYLE_KEY else ""
        lines.append(f"{number}️⃣ {label}{default_note}")
    return "\n".join(lines)


def _handle_style(phone: str, text: str, state: dict) -> None:
    digit = next((ch for ch in text.strip() if ch in "1234"), None)
    if digit is None:
        messaging.send_text(
            phone,
            "Bitte antworte nur mit einer Zahl von 1 bis 4.\n\n" + _style_menu_text(),
        )
        return

    style_key = _STYLE_ORDER[int(digit) - 1]
    conversation_state.update(phone, style=style_key, state="awaiting_payment")
    state = conversation_state.get_or_create(phone)

    _send_teaser(phone, state)
    _send_payment_link(phone, state, with_summary=True)


def _pick_teaser_findings(findings: list) -> list:
    """
    Wählt 1-2 Befunde für den kostenlosen Teaser aus (siehe Chat-Entscheidung:
    "ein bis zwei lebendige Treffer aus der Karte", nicht die volle Liste).
    Moon steht in Lal Kitab für Geist/Gemüt und wird bevorzugt einbezogen;
    Sun/Jupiter als zweiter, meist positiv gefärbter Treffer.
    """
    by_planet = {f.planet: f for f in findings}
    picks = []
    moon = by_planet.get("Moon")
    if moon:
        picks.append(moon)
    for planet in ("Sun", "Jupiter"):
        candidate = by_planet.get(planet)
        if candidate and candidate not in picks:
            picks.append(candidate)
            break
    return picks[:2]


def _send_teaser(phone: str, state: dict) -> None:
    """
    Verzweigt nach der in Rolle 1 gewählten Methode (state["astro_method"],
    siehe claude_service.ASTRO_METHODS) — zwei unabhängige Pfade, keine
    Vermischung der Deutungen (siehe docs/TODO.md Punkt 10).
    """
    if state.get("astro_method") == "jyotish":
        _send_jyotish_teaser(phone, state)
    else:
        _send_lal_kitab_teaser(phone, state)


def _send_lal_kitab_teaser(phone: str, state: dict) -> None:
    try:
        chart = natal_chart.compute(state)
    except Exception:
        logger.exception("Geburtskarten-Berechnung für Teaser fehlgeschlagen für %s", phone)
        return  # kein Teaser, aber der Zahlungslink wird trotzdem verschickt

    teaser_findings = _pick_teaser_findings(chart["findings"])
    if not teaser_findings:
        return

    try:
        teaser_text = claude_service.generate_teaser(state, chart["houses"], teaser_findings)
    except Exception:
        logger.exception("Teaser-Text-Generierung fehlgeschlagen für %s", phone)
        return

    messaging.send_text(phone, teaser_text, localize=False)


def _send_jyotish_teaser(phone: str, state: dict) -> None:
    try:
        chart = natal_chart.compute(state)
        moon_longitude = chart["positions"]["Moon"]["longitude"]
        birth_date = date.fromisoformat(state["birth_date"])
        current = dasha.compute_current_dasha(moon_longitude, birth_date, date.today())
    except Exception:
        logger.exception("Dasha-Berechnung für Teaser fehlgeschlagen für %s", phone)
        return  # kein Teaser, aber der Zahlungslink wird trotzdem verschickt

    if current["mahadasha"] is None or current["antardasha"] is None:
        return  # außerhalb des berechneten Horizonts (siehe dasha.compute_current_dasha)

    effect = jyotish.get_dasha_effect(current["mahadasha"]["lord"], current["antardasha"]["lord"])

    try:
        teaser_text = claude_service.generate_jyotish_teaser(
            state, current["mahadasha"], current["antardasha"], effect
        )
    except Exception:
        logger.exception("Jyotish-Teaser-Text-Generierung fehlgeschlagen für %s", phone)
        return

    messaging.send_text(phone, teaser_text, localize=False)


def _offer(state: dict) -> tuple[str, str, str]:
    """(Name im Chat, Preis in EUR, Produktname in Stripe) für die gewählte Leistung."""
    if state.get("astro_method") == tarot.METHOD:
        return "Tarot-Legung", Config.TAROT_PRICE_EUR, "Persönliche Tarot-Legung (PDF)"
    label = "Jyotish-Auswertung" if state.get("astro_method") == "jyotish" else "Lal-Kitab-Auswertung"
    return label, Config.REPORT_PRICE_EUR, stripe_service.DEFAULT_PRODUCT_NAME


# --- Tarot ------------------------------------------------------------------

def _ask_tarot_question(phone: str) -> None:
    messaging.send_text(
        phone,
        "Welche Frage möchtest du an die Karten stellen? Schreib sie in einem Satz — "
        "oder schick mir eine Sprachnachricht.",
    )


def _handle_tarot_question(phone: str, text: str) -> None:
    question = text.strip()[:500]
    if len(question) < 5:
        _ask_tarot_question(phone)
        return
    conversation_state.update(
        phone, tarot_question=question, tarot_deck=json.dumps(tarot.shuffle_deck()), state="awaiting_draw",
    )
    messaging.send_buttons(
        phone,
        "Denk an deine Frage und misch die Karten, so oft du möchtest. "
        "Wenn es sich richtig anfühlt, zieh sie.",
        TAROT_BUTTONS,
    )


def _handle_tarot_draw(phone: str, text: str, state: dict) -> None:
    words = set(re.findall(r"\w+", text.lower().replace("\ufe0f", "").replace("\u20e3", "")))
    if text == "tarot:draw" or (len(words) <= 4 and words & _DRAW_WORDS):
        _draw_cards(phone, state)
    elif text == "tarot:shuffle" or (len(words) <= 4 and words & _SHUFFLE_WORDS):
        conversation_state.update(phone, tarot_deck=json.dumps(tarot.shuffle_deck()))
        messaging.send_buttons(phone, "Die Karten sind neu gemischt. 🔀", TAROT_BUTTONS)
    else:
        messaging.send_buttons(phone, "Die Karten warten: mischen oder ziehen?", TAROT_BUTTONS)


def _draw_cards(phone: str, state: dict) -> None:
    """Legt die zehn Karten fest (vor der Zahlung, danach unveränderlich),
    zeigt die erste und schickt den Zahlungslink."""
    deck = json.loads(state.get("tarot_deck") or "null") or tarot.shuffle_deck()
    drawn = deck[: tarot.SPREAD_SIZE]
    conversation_state.update(phone, tarot_spread=json.dumps(drawn), state="awaiting_payment")
    state = conversation_state.get_or_create(phone)

    card = tarot.spread(drawn)[0]
    try:
        turned = " (reversed)" if card["reversed"] else ""
        messaging.send_image(
            phone, card["image"],
            f"{card['number']}. {card['position']} · {card['name']}{turned}\n"
            f"A. E. Waite, 1911: “{card['meaning']}”"[:1024],
        )
        teaser = claude_service.generate_tarot_teaser(state, state.get("tarot_question") or "", card)
        if teaser:
            messaging.send_text(phone, teaser, localize=False)
    except Exception:
        logger.exception("Tarot-Vorschau fehlgeschlagen für %s", phone)  # Zahlungslink kommt trotzdem

    _send_payment_link(phone, state, with_summary=True)


def _payment_redirect_urls(phone: str) -> tuple[str, str]:
    """
    Stripe verlangt gültige success_url/cancel_url, aber ohne eigene
    öffentliche Domain (siehe payment_poller.py) müssen das keine
    selbst gehosteten Seiten sein — ein wa.me-/t.me-Link führt den Nutzer
    direkt zurück in den jeweiligen Chat (je nach Kanal, siehe
    messaging.is_telegram()). Falls APP_BASE_URL gesetzt ist (z.B. weil doch
    eine Domain/ein Tunnel eingerichtet wurde), werden stattdessen die
    Seiten aus routes/payment_pages.py verwendet.
    """
    if Config.APP_BASE_URL:
        return (
            f"{Config.APP_BASE_URL}/payment/success?session_id={{CHECKOUT_SESSION_ID}}",
            f"{Config.APP_BASE_URL}/payment/cancel",
        )
    if messaging.is_telegram(phone) and Config.TELEGRAM_BOT_USERNAME:
        return (
            f"https://t.me/{Config.TELEGRAM_BOT_USERNAME}",
            f"https://t.me/{Config.TELEGRAM_BOT_USERNAME}",
        )
    return (
        f"https://wa.me/{Config.BOT_WHATSAPP_NUMBER}?text=Zahlung%20abgeschlossen",
        f"https://wa.me/{Config.BOT_WHATSAPP_NUMBER}?text=Zahlung%20abgebrochen",
    )


def _send_payment_link(phone: str, state: dict, with_summary: bool) -> None:
    success_url, cancel_url = _payment_redirect_urls(phone)

    try:
        _, price, product = _offer(state)
        session = stripe_service.create_checkout_session(
            phone, success_url, cancel_url, price_eur=price, product_name=product
        )
    except Exception:
        logger.exception("Stripe-Checkout-Session fehlgeschlagen für %s", phone)
        messaging.send_text(
            phone,
            "Bei der Erstellung des Zahlungslinks ist ein Fehler aufgetreten. "
            "Bitte versuche es gleich noch einmal.",
        )
        return

    conversation_state.update(phone, stripe_session_id=session["id"])
    _send_payment_message(phone, state, session["url"], with_summary)


def _remind_payment(phone: str, state: dict) -> None:
    """
    Bei erneuter Nachricht im Status awaiting_payment: die bestehende
    Checkout-Session wiederverwenden (kein neuer Link/keine neue Session),
    solange sie noch offen ist. Das hält payment_poller.py in Sync — sonst
    würde jede Erinnerung eine neue Session anlegen, aber nur die zuletzt
    gespeicherte stripe_session_id würde noch abgefragt.
    """
    session_id = state.get("stripe_session_id")
    checkout_url = None
    if session_id:
        try:
            session = stripe_service.get_session(session_id)
            if session.status == "open":
                checkout_url = session.url
        except Exception:
            logger.exception("Stripe-Session-Abfrage fehlgeschlagen für %s", phone)

    if checkout_url is None:
        _send_payment_link(phone, state, with_summary=False)
        return

    _send_payment_message(phone, state, checkout_url, with_summary=False)


def _send_payment_message(phone: str, state: dict, checkout_url: str, with_summary: bool) -> None:
    label, price, _ = _offer(state)
    summary = ""
    if with_summary and state.get("astro_method") == tarot.METHOD:
        summary = f"Alles bereit! Die Karten liegen.\n❓ {state.get('tarot_question')}\n\n"
    elif with_summary:
        birth_date_display = date.fromisoformat(state["birth_date"]).strftime("%d.%m.%Y")
        summary = (
            "Alles bereit! Deine Angaben:\n"
            f"📅 {birth_date_display}\n"
            f"🕐 {state['birth_time']}\n"
            f"📍 {state['birth_place']}\n\n"
        )

    messaging.send_text(
        phone,
        f"{summary}Um deine persönliche {label} ({price} €) "
        f"zu erhalten, schließe bitte die Zahlung ab:\n{checkout_url}\n\n"
        "Sobald die Zahlung bestätigt ist, sende ich dir automatisch deinen Bericht.",
    )
