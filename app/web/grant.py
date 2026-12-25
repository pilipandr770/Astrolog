"""
Abo ohne Zahlung vergeben — zum Ausprobieren und für Freunde. Auf dem Server:

    docker compose exec web python -m app.web.grant name@example.org all 30

Tarife: support, tarot, all.

Gibt einen Anmeldelink aus (30 Minuten gültig, einmal), damit es auch ohne
E-Mail-Versand geht.
"""
import sys
import time

from app.config import Config
from app.db import init_db
from app.web import membership, store


def grant(email: str, plan: str, days: int) -> str:
    email = email.strip().lower()
    if plan not in membership.PLANS or days < 1 or "@" not in email:
        raise ValueError("Aufruf: grant <E-Mail> <support|tarot|all> [Tage]")
    user_id = store.user_for_email(email, "de")
    running = membership.current(user_id)
    if running and running["source"] == "stripe":
        raise ValueError("Zu dieser Adresse läuft schon ein bezahltes Abo")
    now = int(time.time())
    store.create_subscription(user_id, plan, "grant", "de", status="active",
                              period_start=now, period_end=now + days * 86400)
    return f"{Config.WEB_BASE_URL}/de/login/{store.create_login_token(email)}?next=plans"


if __name__ == "__main__":
    args = sys.argv[1:]
    if len(args) not in (2, 3):
        sys.exit("Aufruf: python -m app.web.grant <E-Mail> <support|tarot|all> [Tage]")
    init_db()
    try:
        print(grant(args[0], args[1], int(args[2]) if len(args) == 3 else 30))
    except ValueError as error:
        sys.exit(str(error))
