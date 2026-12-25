"""
Stripe Checkout — оплата перед генерацией отчёта. Флоу (без вебхука, см.
app/services/payment_poller.py — бот на VPS без домена/туннеля, поэтому
Stripe не может достучаться пушем; вместо этого бот сам опрашивает статус):
1. После сбора данных рождения бот шлёт пользователю ссылку на Checkout,
   создавая сессию через create_checkout_session() и сохраняя её id.
2. Пользователь платит.
3. payment_poller.py периодически вызывает get_payment_status(session_id)
   для всех разговоров в состоянии awaiting_payment.
4. Как только payment_status == "paid" — запускается генерация отчёта.

Вебхук (routes/stripe_webhook.py, verify_webhook ниже) оставлен как
альтернативный путь на будущее, если сервер получит публичный HTTPS-адрес
(домен, sslip.io, Cloudflare Tunnel) — тогда подтверждение будет мгновенным
вместо задержки на интервал опроса.

client_reference_id используется, чтобы связать сессию оплаты с
номером телефона пользователя в WhatsApp.
"""
import stripe
from app.config import Config

stripe.api_key = Config.STRIPE_SECRET_KEY


def price_cents(price_eur: str | None = None) -> int:
    """REPORT_PRICE_EUR ("9.99" oder "9,99") in Cent — EINE Quelle für den
    angezeigten und den berechneten Preis."""
    return round(float((price_eur or Config.REPORT_PRICE_EUR).replace(",", ".")) * 100)


DEFAULT_PRODUCT_NAME = "Persönliche Horoskop-Auswertung (PDF + Monatskalender)"


def create_checkout_session(
    phone: str, success_url: str, cancel_url: str,
    price_eur: str | None = None, product_name: str = DEFAULT_PRODUCT_NAME,
) -> dict:
    # Preis direkt aus REPORT_PRICE_EUR (price_data) statt einer festen Stripe-
    # Price-ID: so stimmen Anzeige im Chat und Betrag in Stripe immer überein.
    # Promotion-Codes (z.B. für Felix) legt der Betreiber im Stripe-Dashboard an.
    session = stripe.checkout.Session.create(
        mode="payment",
        line_items=[{
            "price_data": {
                "currency": "eur",
                "unit_amount": price_cents(price_eur),
                "product_data": {"name": product_name},
            },
            "quantity": 1,
        }],
        allow_promotion_codes=True,
        success_url=success_url,
        cancel_url=cancel_url,
        client_reference_id=phone,
    )
    return {"id": session.id, "url": session.url}


def get_session(session_id: str):
    return stripe.checkout.Session.retrieve(session_id)


def get_payment_status(session_id: str) -> str:
    """'paid' | 'unpaid' | 'no_payment_required' — siehe Stripe Checkout Session API."""
    session = get_session(session_id)
    # Bei einem 100-%-Aktionscode meldet Stripe nie "paid", sondern
    # "no_payment_required" — abgeschlossen ist der Kauf trotzdem.
    if session.payment_status == "no_payment_required" and session.status == "complete":
        return "paid"
    return session.payment_status


def verify_webhook(payload: bytes, sig_header: str):
    # Mit leerem Geheimnis könnte jeder eine "gültige" Signatur berechnen und
    # sich selbst als bezahlt markieren. Ohne Geheimnis gibt es keinen Webhook —
    # die Zahlungen laufen dann allein über payment_poller.py.
    if not Config.STRIPE_WEBHOOK_SECRET:
        raise ValueError("Stripe-Webhook ist nicht konfiguriert")
    return stripe.Webhook.construct_event(payload, sig_header, Config.STRIPE_WEBHOOK_SECRET)
