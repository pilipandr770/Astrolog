"""
Gemeinsames Geheimnis für die eingehenden Webhooks. Die Adressen sind aus dem
Internet erreichbar; ohne Prüfung könnte jeder Nachrichten im Namen beliebiger
Nummern einschleusen.

Das Geheimnis wird je Kanal aus SECRET_KEY abgeleitet — keine zusätzliche
.env-Variable. Ändert sich SECRET_KEY, müssen beide Webhooks neu registriert
werden (Admin-Seite → Verbindungen → "Webhook neu setzen").
"""
import hashlib
import hmac

from app.config import Config

EVOLUTION_HEADER = "X-Webhook-Secret"
# Von Telegram vorgegeben: setWebhook(secret_token=...) landet in diesem Header.
TELEGRAM_HEADER = "X-Telegram-Bot-Api-Secret-Token"


def secret(channel: str) -> str:
    return hmac.new(Config.SECRET_KEY.encode(), f"webhook:{channel}".encode(), hashlib.sha256).hexdigest()


def is_valid(channel: str, sent: str | None) -> bool:
    return hmac.compare_digest((sent or "").encode(), secret(channel).encode())
