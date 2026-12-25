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


def _where_it_lives(call, session_id: str):
    """Nach einem Kontowechsel: Links, die vom vorigen Konto verschickt wurden."""
    try:
        return call(session_id)
    except stripe.InvalidRequestError as error:
        if error.code != "resource_missing" or not Config.STRIPE_OLD_SECRET_KEY:
            raise
        return call(session_id, api_key=Config.STRIPE_OLD_SECRET_KEY)


def get_session(session_id: str):
    return _where_it_lives(stripe.checkout.Session.retrieve, session_id)


def expire_session(session_id: str) -> None:
    _where_it_lives(stripe.checkout.Session.expire, session_id)


def create_subscription_session(
    reference: str, success_url: str, cancel_url: str, price_eur: str, product_name: str, email: str,
) -> dict:
    """Monatlich wiederkehrende Zahlung (Stripe Billing), Preis aus den Einstellungen."""
    session = stripe.checkout.Session.create(
        mode="subscription",
        line_items=[{
            "price_data": {
                "currency": "eur",
                "unit_amount": price_cents(price_eur),
                "recurring": {"interval": "month"},
                "product_data": {"name": product_name},
            },
            "quantity": 1,
        }],
        customer_email=email,
        allow_promotion_codes=True,
        success_url=success_url,
        cancel_url=cancel_url,
        client_reference_id=reference,
    )
    return {"id": session.id, "url": session.url}


def get_subscription(subscription_id: str) -> dict:
    """{"status", "period_start", "period_end", "cancel_at_end"}"""
    subscription = stripe.Subscription.retrieve(subscription_id)
    # neuere API-Versionen führen den Zeitraum an der Position statt am Abo
    holder = subscription if "current_period_end" in subscription else subscription["items"]["data"][0]
    return {
        "status": subscription["status"],
        "period_start": holder["current_period_start"],
        "period_end": holder["current_period_end"],
        "cancel_at_end": bool(subscription["cancel_at_period_end"]),
    }


def set_cancel_at_period_end(subscription_id: str, value: bool) -> None:
    stripe.Subscription.modify(subscription_id, cancel_at_period_end=value)


def cancel_subscription(subscription_id: str) -> None:
    """Sofort beenden — nur beim Löschen des Kontos."""
    stripe.Subscription.cancel(subscription_id)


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
