"""
Umsatz der Astrolog-Dienste, direkt aus Stripe gelesen.

Das Stripe-Konto nutzen auch andere Projekte (und nach einem Wechsel zählt
auch das vorige Konto mit): gezählt wird nur, was nach der
Zahlung an unsere Adressen zurückführt (Telegram-Bot, WhatsApp-Nummer,
Website). So fehlt nichts, was das eigene Gedächtnis vergisst: eine zweite
Bestellung im selben Chat, Abo-Verlängerungen, gelöschte Konten.
"""
import logging
import time
from datetime import datetime
from zoneinfo import ZoneInfo

import stripe

from app.config import Config
from app.services import stripe_service
from app.web import horoscope, i18n, numerology, service

logger = logging.getLogger(__name__)

CACHE_SECONDS = 600
TIMEZONE = ZoneInfo("Europe/Berlin")
PAID = ("paid", "no_payment_required")
_cache = {"at": 0.0, "payments": None}


def _own_addresses() -> list[tuple[str, str]]:
    addresses = [
        ("Telegram", Config.TELEGRAM_BOT_USERNAME and f"https://t.me/{Config.TELEGRAM_BOT_USERNAME}"),
        ("WhatsApp", Config.BOT_WHATSAPP_NUMBER and f"https://wa.me/{Config.BOT_WHATSAPP_NUMBER}"),
        ("Website", Config.WEB_BASE_URL.rstrip("/")),
        ("Bot", Config.APP_BASE_URL and f"{Config.APP_BASE_URL.rstrip('/')}/payment"),
    ]
    return [(channel, address) for channel, address in addresses if address]


def _channel(success_url: str) -> str:
    for channel, address in _own_addresses():
        if success_url == address or success_url.startswith((address + "/", address + "?")):
            return channel
    return ""


def _product_names() -> dict:
    """Produktname bei Stripe (in jeder Sprache) -> Dienst."""
    labels = {"tarot": "Tarot", horoscope.SERVICE: "Lal Kitab", horoscope.JYOTISH: "Jyotish",
              numerology.SERVICE: "Numerologie"}
    names = {
        stripe_service.DEFAULT_PRODUCT_NAME: "Horoskop (Bot)",
        "Goroskop Astrology": "Horoskop (Bot)",
        "Persönliche Tarot-Legung (PDF)": "Tarot",
        "Persönliche Numerologie (PDF)": "Numerologie",
    }
    for lang in i18n.LANGUAGES:
        for key, label in labels.items():
            names[i18n.t(lang, service.PRODUCT_NAMES[key])] = label
        for plan in ("support", "tarot", "all"):
            names[i18n.t(lang, f"plan_product_{plan}")] = f"Abo {i18n.t('de', f'plan_{plan}')}"
    return names


def _description(holder) -> str:
    lines = holder["line_items" if "line_items" in holder else "lines"]["data"]
    return lines[0]["description"] if lines else ""


def _refunded(session) -> int:
    intent = session["payment_intent"]
    charge = intent["latest_charge"] if intent else None
    return charge["amount_refunded"] if charge else 0


def _code(session) -> str:
    """Name des eingelösten Aktionscodes, z. B. FELIX."""
    details = session["total_details"]
    if not details or not details["amount_discount"]:
        return ""
    coupons = [item["discount"]["coupon"] for item in details["breakdown"]["discounts"]]
    return ", ".join(coupon["name"] or coupon["id"] for coupon in coupons)


def _sessions():
    """Alle Bezahlseiten beider Konten, jeweils mit dem Schlüssel ihres Kontos."""
    seen = set()
    for key in filter(None, (Config.STRIPE_SECRET_KEY, Config.STRIPE_OLD_SECRET_KEY)):
        sessions = stripe.checkout.Session.list(
            limit=100, api_key=key,
            expand=["data.line_items", "data.payment_intent.latest_charge", "data.total_details.breakdown"])
        for session in sessions.auto_paging_iter():
            if session["id"] not in seen:
                seen.add(session["id"])
                yield key, session


def _fetch() -> list[dict]:
    names = _product_names()
    payments = []

    def add(when, channel, description, cents, refunded, customer, code):
        # "1 × Name (at €9.00 / month)" bei Rechnungen: der bekannte Name genügt
        product = names.get(description) or next((v for k, v in names.items() if k in description), description)
        payments.append({"when": when, "channel": channel, "product": product or "?", "cents": cents,
                         "refunded": refunded, "customer": customer, "code": code})

    for key, session in _sessions():
        channel = _channel(session["success_url"] or "")
        if not channel or session["status"] != "complete":
            continue
        reference = session["client_reference_id"] or ""
        customer = "" if reference.startswith("web:") else reference
        if session["mode"] == "subscription":
            # jede bezahlte Monatsrechnung zählt, auch die Verlängerungen
            invoices = stripe.Invoice.list(subscription=session["subscription"], status="paid", limit=100,
                                           api_key=key)
            for invoice in invoices.auto_paging_iter():
                add(invoice["created"], channel, _description(invoice), invoice["amount_paid"], 0, customer,
                    _code(session) if invoice["total_discount_amounts"] else "")
        elif session["payment_status"] in PAID:
            add(session["created"], channel, _description(session), session["amount_total"],
                _refunded(session), customer, _code(session))
    return sorted(payments, key=lambda p: p["when"], reverse=True)


def load(refresh: bool = False) -> tuple[list[dict] | None, str]:
    """(Zahlungen, Fehlermeldung). Bei einem Ausfall der zuletzt gelesene Stand."""
    if not Config.STRIPE_SECRET_KEY:
        return None, "Stripe ist nicht eingerichtet."
    if refresh or _cache["payments"] is None or time.time() - _cache["at"] > CACHE_SECONDS:
        try:
            _cache.update(payments=_fetch(), at=time.time())
        except Exception:
            logger.exception("Zahlungen konnten nicht aus Stripe gelesen werden")
            return _cache["payments"], "Stripe ist gerade nicht erreichbar."
    return _cache["payments"], ""


def _group(payments: list[dict], key) -> list[dict]:
    groups: dict = {}
    for payment in payments:
        group = groups.setdefault(key(payment), {"name": key(payment), "count": 0, "cents": 0})
        group["count"] += 1
        group["cents"] += payment["cents"] - payment["refunded"]
    return list(groups.values())


def day(timestamp: int) -> str:
    return datetime.fromtimestamp(timestamp, TIMEZONE).strftime("%d.%m.%Y %H:%M")


def month(timestamp: int) -> str:
    return datetime.fromtimestamp(timestamp, TIMEZONE).strftime("%m.%Y")


def summary(payments: list[dict], now: float | None = None) -> dict:
    """Summen abzüglich Erstattungen, ohne Stripe-Gebühren."""
    this_month = month(now or time.time())
    total = lambda rows: {"count": len(rows), "cents": sum(p["cents"] - p["refunded"] for p in rows)}
    return {
        "month": total([p for p in payments if month(p["when"]) == this_month]),
        "year": total([p for p in payments if month(p["when"])[3:] == this_month[3:]]),
        "all": total(payments),
        "refunded": sum(p["refunded"] for p in payments),
        "by_product": sorted(_group(payments, lambda p: p["product"]), key=lambda g: -g["cents"]),
        "by_channel": sorted(_group(payments, lambda p: p["channel"]), key=lambda g: -g["cents"]),
        "by_month": _group(payments, lambda p: month(p["when"]))[:12],
        "by_code": _group([p for p in payments if p["code"]], lambda p: p["code"]),
        "recent": [{**p, "date": day(p["when"])} for p in payments[:50]],
    }
