"""
Ablauf einer Bestellung auf der Website (Tarot-Legung, Horoskop oder Zahlen): Kostprobe,
Bezahlung, Text, PDF.

claude_service, stripe_service und pdf_generator werden erst beim Aufruf
importiert: WeasyPrint und die Astrologie-Module braucht der Seitenaufbau nicht.
"""
import json
import logging
import os
import threading
import time

from app.config import Config
from app.services import tarot
from app.web import horoscope, i18n, jyotish, mail, numerology, store

logger = logging.getLogger(__name__)

# Sprachnamen für die Anweisung an das Sprachmodell
LANGUAGE_NAMES = {"ru": "Russisch", "de": "Deutsch", "uk": "Ukrainisch", "en": "Englisch"}
MAX_ATTEMPTS = 3
STALE_GENERATION_SECONDS = 15 * 60
CHECKOUT_LIFETIME_SECONDS = 26 * 3600     # Stripe-Checkout verfällt nach 24 h
UNPAID_KEPT_SECONDS = 7 * 24 * 3600
PRODUCT_NAMES = {
    "tarot": "product_name", horoscope.SERVICE: "horoscope_product_name", horoscope.JYOTISH: "jyotish_product_name",
    numerology.SERVICE: "num_product_name",
}
_last_check: dict[str, float] = {}


def reports_dir() -> str:
    return os.path.join(os.path.dirname(os.path.abspath(Config.DATABASE_PATH)), "reports", "web")


def pdf_path(reading_id: str) -> str:
    return os.path.join(reports_dir(), f"{reading_id}.pdf")


def sales_open() -> bool:
    """Ohne E-Mail könnte ein Kunde nach dem Löschen der Cookies nicht mehr an
    seine bezahlte Legung — dann wird nicht verkauft."""
    return Config.WEB_SALES_ENABLED and bool(Config.WEB_BASE_URL) and (mail.is_configured() or Config.WEB_DEV_MODE)


def price_eur(service: str) -> str:
    if service == numerology.SERVICE:
        return Config.NUMEROLOGY_PRICE_EUR or Config.REPORT_PRICE_EUR
    return Config.REPORT_PRICE_EUR if service in horoscope.SERVICES else Config.TAROT_PRICE_EUR


def price_cents(service: str = "tarot") -> int:
    return round(float(price_eur(service).replace(",", ".")) * 100)


def spread_of(reading: dict) -> list[dict]:
    return tarot.spread(json.loads(reading["spread"])) if reading.get("spread") else []


def _spread_for_model(reading: dict) -> list[dict]:
    """Karten mit den Namen, die auch die Seite zeigt."""
    lang = reading["lang"]
    return [
        {**card, "display_name": i18n.card_name(card["card_id"], lang),
         "display_position": i18n.position_name(card["number"], lang)}
        for card in spread_of(reading)
    ]


def _language(reading: dict) -> dict:
    return {"language": LANGUAGE_NAMES[reading["lang"]]}


def teaser(reading: dict) -> str:
    from app.services import claude_service

    if reading.get("teaser"):
        return reading["teaser"]
    if reading["service"] == horoscope.SERVICE:
        text = horoscope.teaser(reading, LANGUAGE_NAMES[reading["lang"]])
    elif reading["service"] == horoscope.JYOTISH:
        text = jyotish.teaser(reading, LANGUAGE_NAMES[reading["lang"]])
    elif reading["service"] == numerology.SERVICE:
        text = numerology.teaser(reading, LANGUAGE_NAMES[reading["lang"]])
    else:
        first = _spread_for_model(reading)[0]
        text = claude_service.generate_tarot_teaser(_language(reading), reading["question"], first)
    store.update_reading(reading["id"], teaser=text)
    return text


def start_checkout(reading: dict, email: str) -> str:
    from app.services import stripe_service

    lang = reading["lang"]
    # Eine noch offene Zahlungsseite wird weiterverwendet: sonst könnte jemand
    # in einem alten Tab bezahlen, dessen Sitzung wir nicht mehr kennen.
    if reading.get("stripe_session_id"):
        old = stripe_service.get_session(reading["stripe_session_id"])
        if old.status == "open" and old.url:
            store.update_reading(reading["id"], status="awaiting_payment", user_id=store.user_for_email(email, lang))
            return old.url
    page = f"{Config.WEB_BASE_URL}/{lang}/reading/{reading['id']}"
    session = stripe_service.create_checkout_session(
        phone=f"web:{reading['id']}",
        success_url=page,
        cancel_url=page,
        price_eur=price_eur(reading["service"]),
        product_name=i18n.t(lang, PRODUCT_NAMES[reading["service"]]),
    )
    store.update_reading(
        reading["id"], status="awaiting_payment", stripe_session_id=session["id"],
        user_id=store.user_for_email(email, lang), consent_at=int(time.time()), price_cents=price_cents(reading["service"]),
    )
    return session["url"]


def check_payment(reading: dict, min_interval: float = 4.0) -> None:
    """Fragt Stripe selbst (ohne Webhook) und startet bei Erfolg die Erstellung."""
    from app.services import stripe_service

    if reading["status"] != "awaiting_payment" or not reading.get("stripe_session_id"):
        return
    now = time.time()
    if now - _last_check.get(reading["id"], 0) < min_interval:
        return
    _last_check[reading["id"]] = now
    if stripe_service.get_payment_status(reading["stripe_session_id"]) != "paid":
        return
    _last_check.pop(reading["id"], None)
    if store.move(reading["id"], "awaiting_payment", "paid"):
        start_generation(reading["id"])


def start_generation(reading_id: str) -> None:
    threading.Thread(target=generate, args=(reading_id,), daemon=True).start()


def _make_tarot_report(reading: dict, path: str) -> dict:
    from app.services import claude_service, pdf_generator

    spread = _spread_for_model(reading)
    result = claude_service.generate_tarot_reading(_language(reading), reading["question"], spread)
    for card, text in zip(spread, result["cards"]):
        text["position_name"], text["card_name"] = card["display_position"], card["display_name"]
    pdf_generator.generate_tarot_report_pdf(
        path, reading["question"], spread, result, i18n.t(reading["lang"], "pdf_about"),
    )
    return result


def generate(reading_id: str) -> bool:
    if not store.move(reading_id, "paid", "generating"):
        return False
    reading = store.get_reading(reading_id)
    try:
        os.makedirs(reports_dir(), exist_ok=True)
        if reading["service"] == horoscope.SERVICE:
            result = horoscope.make_report(reading, LANGUAGE_NAMES[reading["lang"]], pdf_path(reading_id))
        elif reading["service"] == horoscope.JYOTISH:
            result = jyotish.make_report(reading, LANGUAGE_NAMES[reading["lang"]], pdf_path(reading_id))
        elif reading["service"] == numerology.SERVICE:
            result = numerology.make_report(reading, LANGUAGE_NAMES[reading["lang"]], pdf_path(reading_id))
        else:
            result = _make_tarot_report(reading, pdf_path(reading_id))
    except Exception:
        logger.exception("Legung %s konnte nicht erstellt werden", reading_id)
        store.update_reading(reading_id, status="failed", attempts=reading["attempts"] + 1)
        if reading["attempts"] + 1 >= MAX_ATTEMPTS:
            _alert_operator(reading_id)
        return False
    store.update_reading(reading_id, status="ready", interpretation=json.dumps(result, ensure_ascii=False),
                         ready_at=int(time.time()))
    _notify(reading)
    return True


def _notify(reading: dict) -> None:
    user = store.get_user(reading["user_id"]) if reading.get("user_id") else None
    if not user or not mail.is_configured():
        return
    lang = reading["lang"]
    try:
        token = store.create_login_token(user["email"])
        link = f"{Config.WEB_BASE_URL}/{lang}/login/{token}"
        mail.send(user["email"], i18n.t(lang, "mail_ready_subject"), i18n.t(lang, "mail_ready_body").format(link=link))
    except Exception:
        logger.exception("Benachrichtigung zur Legung %s fehlgeschlagen", reading["id"])


def _alert_operator(reading_id: str) -> None:
    """Bezahlt, aber kein Bericht: der Anbieter muss nachsehen oder erstatten."""
    logger.error("Legung %s ist bezahlt und nach %s Versuchen ohne Bericht", reading_id, MAX_ATTEMPTS)
    if not mail.is_configured():
        return
    try:
        mail.send(Config.MAIL_FROM, "Bezahlte Legung ohne Bericht",
                  f"Legung {reading_id}: bezahlt, {MAX_ATTEMPTS} Versuche fehlgeschlagen. Bitte prüfen oder erstatten.")
    except Exception:
        logger.exception("Meldung an den Anbieter konnte nicht gesendet werden")


def run_once() -> None:
    """Ein Durchlauf des Hintergrunddienstes: offene Zahlungen, Wiederholungen,
    Aufräumen. Fängt Kunden auf, die den Tab nach der Zahlung geschlossen haben."""
    now = time.time()
    for reading in store.readings_with_status("awaiting_payment"):
        # Erst bei Stripe nachfragen, dann verfallen lassen: nach einem längeren
        # Ausfall kann eine alte Sitzung längst bezahlt sein.
        try:
            check_payment(reading, min_interval=0)
        except Exception:
            logger.exception("Stripe-Statusabfrage fehlgeschlagen für %s", reading["id"])
            continue
        if now - reading["updated_at"] > CHECKOUT_LIFETIME_SECONDS:
            store.move(reading["id"], "awaiting_payment", "drawn")
    for reading in store.readings_with_status("generating"):
        if now - reading["updated_at"] > STALE_GENERATION_SECONDS:
            store.move(reading["id"], "generating", "paid")
    for reading in store.readings_with_status("failed"):
        if reading["attempts"] < MAX_ATTEMPTS:
            store.move(reading["id"], "failed", "paid")
    for reading in store.readings_with_status("paid"):
        generate(reading["id"])
    from app.web import membership   # membership nutzt dieses Modul
    membership.run_once()
    store.purge_unpaid(UNPAID_KEPT_SECONDS)


def _run_forever() -> None:
    while True:
        try:
            run_once()
        except Exception:
            logger.exception("Fehler im Hintergrunddienst der Website")
        time.sleep(Config.PAYMENT_POLL_INTERVAL_SECONDS)


def start_worker() -> None:
    # Ein Neustart bricht laufende Erstellungen ab — sie beginnen von vorn.
    for reading in store.readings_with_status("generating"):
        store.move(reading["id"], "generating", "paid")
    threading.Thread(target=_run_forever, daemon=True).start()
