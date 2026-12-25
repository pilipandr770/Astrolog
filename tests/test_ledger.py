"""Umsatz aus Stripe (app/services/ledger.py) — Stripe selbst wird nachgebildet."""
from types import SimpleNamespace

import pytest

from app.config import Config
from app.services import ledger

NOW = 1_798_200_000  # Dezember 2026


class Listing:
    def __init__(self, rows):
        self.rows = rows

    def auto_paging_iter(self):
        return iter(self.rows)


def session(url, cents, product, reference="tg:1", status="complete", paid="paid", mode="payment",
            refunded=0, created=NOW, subscription=None):
    return {
        "success_url": url, "cancel_url": url, "status": status, "payment_status": paid, "mode": mode,
        "client_reference_id": reference, "amount_total": cents, "created": created, "subscription": subscription,
        "payment_intent": {"latest_charge": {"amount_refunded": refunded}},
        "line_items": {"data": [{"description": product}]},
    }


@pytest.fixture
def stripe_data(monkeypatch):
    monkeypatch.setattr(Config, "STRIPE_SECRET_KEY", "sk_test_x")
    monkeypatch.setattr(Config, "TELEGRAM_BOT_USERNAME", "AstroBot")
    monkeypatch.setattr(Config, "BOT_WHATSAPP_NUMBER", "380000000000")
    monkeypatch.setattr(Config, "WEB_BASE_URL", "https://astro.example")
    monkeypatch.setattr(Config, "APP_BASE_URL", "")
    ledger._cache.update(at=0.0, payments=None)
    data = SimpleNamespace(sessions=[], invoices={}, calls=0)

    def sessions(**kwargs):
        data.calls += 1
        return Listing(data.sessions)

    monkeypatch.setattr(ledger.stripe.checkout.Session, "list", sessions)
    monkeypatch.setattr(ledger.stripe.Invoice, "list",
                        lambda subscription, **kwargs: Listing(data.invoices[subscription]))
    yield data
    ledger._cache.update(at=0.0, payments=None)


def test_only_our_completed_and_paid_sessions_count(stripe_data):
    stripe_data.sessions = [
        session("https://t.me/AstroBot", 999, "Persönliche Tarot-Legung (PDF)"),
        session("https://wa.me/380000000000?text=Zahlung%20abgeschlossen", 900, "Goroskop Astrology"),
        session("https://astro.example/ru/reading/abc", 300, "Расклад Таро «Кельтский крест» (PDF)", "web:abc"),
        # anderes Projekt, ähnlicher Name, offen, unbezahlt
        session("https://other.example/done", 5000, "Beratung"),
        session("https://t.me/AstroBotFake", 100, "Beratung"),
        session("https://t.me/AstroBot", 999, "Persönliche Tarot-Legung (PDF)", status="open", paid="unpaid"),
        session("https://t.me/AstroBot", 999, "Persönliche Tarot-Legung (PDF)", paid="unpaid"),
    ]
    payments, error = ledger.load()
    assert error == ""
    assert sorted((p["channel"], p["cents"]) for p in payments) == [
        ("Telegram", 999), ("Website", 300), ("WhatsApp", 900)]
    assert {p["product"] for p in payments} >= {"Tarot", "Horoskop (Bot)"}
    assert [p["customer"] for p in payments if p["channel"] == "Website"] == [""]


def test_every_paid_subscription_invoice_counts(stripe_data):
    stripe_data.sessions = [session("https://astro.example/de/plans?done=1", 1900, "Abo Alles inklusive",
                                    "web:sub:x", mode="subscription", subscription="sub_1")]
    invoice = {"created": NOW, "amount_paid": 1900,
               "lines": {"data": [{"description": "1 × Abo «Alles» (at €19.00 / month)"}]}}
    stripe_data.invoices["sub_1"] = [invoice, {**invoice, "created": NOW - 31 * 86400}]
    payments, _ = ledger.load()
    assert [p["cents"] for p in payments] == [1900, 1900]
    book = ledger.summary(payments, now=NOW)
    assert book["month"] == {"count": 1, "cents": 1900}
    assert book["all"] == {"count": 2, "cents": 3800}
    assert len(book["by_month"]) == 2


def test_refunds_are_subtracted(stripe_data):
    stripe_data.sessions = [session("https://t.me/AstroBot", 999, "Goroskop Astrology", refunded=999),
                            session("https://t.me/AstroBot", 300, "Persönliche Tarot-Legung (PDF)")]
    book = ledger.summary(ledger.load()[0], now=NOW)
    assert book["all"] == {"count": 2, "cents": 300}
    assert book["refunded"] == 999


def test_cached_and_kept_when_stripe_fails(stripe_data, monkeypatch):
    stripe_data.sessions = [session("https://t.me/AstroBot", 300, "Persönliche Tarot-Legung (PDF)")]
    ledger.load()
    ledger.load()
    assert stripe_data.calls == 1

    def broken(**kwargs):
        raise RuntimeError("down")

    monkeypatch.setattr(ledger.stripe.checkout.Session, "list", broken)
    payments, error = ledger.load(refresh=True)
    assert len(payments) == 1 and "nicht erreichbar" in error


def test_without_key_no_call(monkeypatch):
    monkeypatch.setattr(Config, "STRIPE_SECRET_KEY", "")
    assert ledger.load()[0] is None
