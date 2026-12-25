"""
Abos der Website: Tarife, Kontingente, Stripe-Abo ohne Webhook.

Den Stand fragt die Website selbst bei Stripe ab: nach der Zahlung, am Ende
eines Zeitraums und sonst höchstens einmal je Stunde. Abos mit source "grant"
vergibt der Betreiber (app/web/grant.py) — für Tests und Freunde, ohne Zahlung.
"""
import logging
import time

from app.config import Config
from app.web import i18n, mail, service, store

logger = logging.getLogger(__name__)

# per_service: ein Bericht je Dienst und Monat statt eines Berichts je Monat
PLANS = {"month": {"per_service": False}, "all": {"per_service": True}}
READINGS_PER_PERIOD = 1
REFRESH_SECONDS = 3600
STRIPE_STATUS = {
    "active": "active", "trialing": "active",
    "past_due": "past_due", "unpaid": "past_due", "paused": "past_due", "incomplete": "past_due",
    "canceled": "ended", "incomplete_expired": "ended",
}


def price_eur(plan: str) -> str:
    return Config.SUB_ALL_PRICE_EUR if plan == "all" else Config.SUB_MONTH_PRICE_EUR


def price_cents(plan: str) -> int:
    return round(float(price_eur(plan).replace(",", ".")) * 100)


def message_limit(plan: str) -> int:
    return Config.SUB_ALL_MESSAGES if plan == "all" else Config.SUB_MONTH_MESSAGES


def on_sale(plan: str) -> bool:
    return bool(price_eur(plan)) and service.sales_open()


def refresh(subscription: dict, force: bool = False) -> dict:
    """Gleicht ein Abo mit der Wirklichkeit ab. Ist Stripe nicht erreichbar,
    bleibt der gespeicherte Stand."""
    now = int(time.time())
    if subscription["status"] == "ended":
        return subscription
    if subscription["source"] == "grant":
        if subscription["period_end"] <= now:
            store.update_subscription(subscription["id"], status="ended")
    elif force or now - subscription["checked_at"] >= REFRESH_SECONDS or (
        subscription["status"] == "active" and subscription["period_end"] <= now
    ):
        try:
            if subscription["status"] == "pending":
                _check_checkout(subscription)
            else:
                state = _stripe_state(subscription["stripe_subscription_id"])
                store.update_subscription(subscription["id"], checked_at=now, **state)
        except Exception:
            logger.exception("Abo %s konnte nicht bei Stripe abgefragt werden", subscription["id"])
    return store.get_subscription(subscription["id"])


def _stripe_state(stripe_subscription_id: str) -> dict:
    from app.services import stripe_service

    state = stripe_service.get_subscription(stripe_subscription_id)
    return {
        "status": STRIPE_STATUS.get(state["status"], "past_due"),
        "period_start": state["period_start"], "period_end": state["period_end"],
        "cancel_at_end": int(state["cancel_at_end"]),
    }


def _check_checkout(subscription: dict) -> None:
    from app.services import stripe_service

    if not subscription["stripe_session_id"]:
        store.move_subscription(subscription["id"], "pending", "ended")
        return
    session = stripe_service.get_session(subscription["stripe_session_id"])
    if session.status == "open":
        store.update_subscription(subscription["id"], checked_at=int(time.time()))
    elif session.status == "expired":
        store.move_subscription(subscription["id"], "pending", "ended")
    elif session.status == "complete" and session.payment_status in ("paid", "no_payment_required"):
        state = _stripe_state(session.subscription)
        status = state.pop("status")
        store.update_subscription(subscription["id"], stripe_subscription_id=session.subscription,
                                  checked_at=int(time.time()), **state)
        # nur ein Durchlauf gewinnt, so geht die Bestätigung einmal raus
        if store.move_subscription(subscription["id"], "pending", status):
            _confirm(store.get_subscription(subscription["id"]))


def _confirm(subscription: dict) -> None:
    """Bestätigung des Vertrags per E-Mail."""
    user = store.get_user(subscription["user_id"])
    if not user or not mail.is_configured():
        return
    lang = subscription["lang"]
    body = i18n.t(lang, "mail_sub_body").format(
        plan=i18n.t(lang, f"plan_{subscription['plan']}"),
        price=f"{(subscription['price_cents'] or 0) / 100:.2f}",
        cancel=f"{Config.WEB_BASE_URL}/{lang}/kuendigen",
        terms=f"{Config.WEB_BASE_URL}/{lang}/agb",
        withdrawal=f"{Config.WEB_BASE_URL}/{lang}/widerruf",
    )
    try:
        mail.send(user["email"], i18n.t(lang, "mail_sub_subject"), body)
    except Exception:
        logger.exception("Abo-Bestätigung %s konnte nicht gesendet werden", subscription["id"])


def current(user_id: int | None) -> dict | None:
    """Das nicht beendete Abo eines Kontos (auch mit offener Zahlung), sonst None."""
    if not user_id:
        return None
    found = None
    for subscription in store.subscriptions_of(user_id):
        subscription = refresh(subscription)
        if subscription["status"] == "active":
            return subscription
        if subscription["status"] == "past_due" and not found:
            found = subscription
    return found


def active(user_id: int | None) -> dict | None:
    """Das Abo, aus dem jetzt abgehoben werden darf."""
    subscription = current(user_id)
    if subscription and subscription["status"] == "active" and subscription["period_end"] > time.time():
        return subscription
    return None


def messages_left(subscription: dict) -> int:
    return max(0, message_limit(subscription["plan"]) - store.questions_of_period(subscription))


def can_redeem(subscription: dict, service_name: str) -> bool:
    used = store.redeemed_services(subscription, service.MAX_ATTEMPTS)
    if PLANS[subscription["plan"]]["per_service"]:
        used = [name for name in used if name == service_name]
    return len(used) < READINGS_PER_PERIOD


def redeem(reading_id: str, subscription: dict) -> bool:
    if not store.redeem(reading_id, subscription, PLANS[subscription["plan"]]["per_service"],
                        READINGS_PER_PERIOD, service.MAX_ATTEMPTS):
        return False
    service.start_generation(reading_id)
    return True


def start_checkout(user: dict, plan: str, lang: str) -> str:
    """Adresse der Stripe-Zahlungsseite. Der Aufrufer prüft, dass noch kein Abo läuft."""
    from app.services import stripe_service

    page = f"{Config.WEB_BASE_URL}/{lang}/plans"
    for pending in store.subscriptions_of(user["id"]):
        if pending["status"] != "pending" or not pending["stripe_session_id"]:
            continue
        # offene Zahlungsseite weiterverwenden, sonst könnte man zwei Abos abschließen
        old = stripe_service.get_session(pending["stripe_session_id"])
        if old.status == "open" and pending["plan"] == plan and old.url:
            return old.url
        if old.status == "open":
            stripe_service.expire_session(pending["stripe_session_id"])
            store.move_subscription(pending["id"], "pending", "ended")
        else:
            refresh(pending, force=True)
            if current(user["id"]):
                return page
    subscription_id = store.create_subscription(
        user["id"], plan, "stripe", lang, price_cents=price_cents(plan), consent_at=int(time.time()),
    )
    session = stripe_service.create_subscription_session(
        reference=f"web:sub:{subscription_id}", success_url=f"{page}?done=1", cancel_url=page,
        price_eur=price_eur(plan), product_name=i18n.t(lang, f"plan_product_{plan}"), email=user["email"],
    )
    store.update_subscription(subscription_id, stripe_session_id=session["id"])
    return session["url"]


def check_pending(user_id: int) -> None:
    """Gleich nach der Rückkehr von Stripe nachsehen."""
    for subscription in store.subscriptions_of(user_id):
        if subscription["status"] == "pending":
            refresh(subscription, force=True)


def set_cancel(subscription: dict, value: bool) -> None:
    """Kündigen zum Ende des Zeitraums (value=True) oder die Kündigung zurücknehmen."""
    from app.services import stripe_service

    if subscription["source"] == "stripe":
        stripe_service.set_cancel_at_period_end(subscription["stripe_subscription_id"], value)
    store.update_subscription(subscription["id"], cancel_at_end=int(value))


def cancel_all(user_id: int) -> int:
    """Kündigungsknopf: beendet jedes bezahlte Abo des Kontos zum Ende des
    Zeitraums. Gibt das späteste Ende zurück, 0 wenn keines lief."""
    ends = 0
    for subscription in store.subscriptions_of(user_id):
        subscription = refresh(subscription, force=True)
        if subscription["source"] == "stripe" and subscription["status"] in ("active", "past_due"):
            set_cancel(subscription, True)
            ends = max(ends, subscription["period_end"])
    return ends


def end_all(user_id: int) -> None:
    """Vor dem Löschen des Kontos: nichts darf weiter abgebucht werden. Wirft,
    wenn Stripe das nicht bestätigt — dann bleibt das Konto bestehen."""
    from app.services import stripe_service

    for subscription in store.subscriptions_of(user_id):
        if subscription["status"] in ("active", "past_due"):
            # bei Stripe schon beendet? Dann gibt es nichts mehr abzubrechen
            subscription = refresh(subscription, force=True)
        if subscription["status"] == "pending" and subscription["stripe_session_id"]:
            session = stripe_service.get_session(subscription["stripe_session_id"])
            if session.status == "open":
                stripe_service.expire_session(subscription["stripe_session_id"])
            elif session.status == "complete":
                stripe_service.cancel_subscription(session.subscription)
        elif subscription["status"] in ("active", "past_due") and subscription["source"] == "stripe":
            stripe_service.cancel_subscription(subscription["stripe_subscription_id"])
        store.update_subscription(subscription["id"], status="ended")


def run_once() -> None:
    """Kunden, die den Tab nach der Zahlung geschlossen haben."""
    for subscription in store.subscriptions_with_status("pending"):
        refresh(subscription, force=True)
