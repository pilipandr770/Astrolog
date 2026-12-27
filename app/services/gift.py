"""
Geschenk-Ausgabe eines Berichts: Deckblatt mit Namen und Glückwünsche vor dem
fertigen PDF (pdf_generator.gift_pdf). Name und Gruß werden nirgends
gespeichert, jede Datei entsteht beim Herunterladen.

Für Berichte aus dem Bot gibt es eine eigene Seite der Website unter einem
zufälligen Schlüssel: offer() legt eine Kopie des Berichts ab und schickt den
Link. Telefonnummern stehen dabei weder in der Adresse noch in der Tabelle.
"""
import logging
import os
import re
import secrets
import shutil
import time
import unicodedata
from contextlib import closing

from app.config import Config
from app.db import get_connection
from app.web import i18n

logger = logging.getLogger(__name__)

OCCASIONS = ("birthday", "gift", "self")
NAME_LENGTH, GREETING_LENGTH = 40, 500
LINK_DAYS = 90      # danach verfällt der Link aus dem Chat: Berichte enthalten Geburtsdaten
TOKEN = re.compile(r"^[A-Za-z0-9_-]{16,64}$")


def clean(text: str, limit: int, lines: bool = False) -> str:
    """Eine Zeile (oder mit lines=True mehrere) ohne Steuerzeichen und ohne
    Emojis außerhalb der Schriften im PDF — die würden als leere Kästen gedruckt."""
    text = (text or "").replace("\r\n", "\n")
    kept = "".join(
        c for c in text
        if (c == "\n" and lines) or (ord(c) <= 0xFFFF and unicodedata.category(c)[0] != "C") or c == " "
    ).replace("\ufe0f", "")
    if lines:
        kept = re.sub(r"\n{3,}", "\n\n", "\n".join(" ".join(line.split()) for line in kept.split("\n")))
    else:
        kept = " ".join(kept.split())
    return kept.strip()[:limit].strip()


def directory() -> str:
    return os.path.join(os.path.dirname(os.path.abspath(Config.DATABASE_PATH)), "reports", "gifts")


def report_path(token: str) -> str:
    return os.path.join(directory(), f"{token}.pdf")


def _expired_before() -> int:
    return int(time.time()) - LINK_DAYS * 86400


def _purge() -> None:
    with closing(get_connection()) as conn, conn:
        old = conn.execute("SELECT token FROM web_gifts WHERE created_at < ?", (_expired_before(),)).fetchall()
        for row in old:
            if os.path.exists(report_path(row["token"])):
                os.remove(report_path(row["token"]))
        conn.execute("DELETE FROM web_gifts WHERE created_at < ?", (_expired_before(),))


def find(token: str) -> dict | None:
    if not TOKEN.match(token):
        return None
    with closing(get_connection()) as conn:
        row = conn.execute("SELECT * FROM web_gifts WHERE token = ? AND created_at >= ?",
                           (token, _expired_before())).fetchone()
    return dict(row) if row and os.path.exists(report_path(token)) else None


def register(path: str, lang: str, kind: str) -> str:
    """Kopie des Berichts ablegen; die nächste Bestellung überschreibt das Original."""
    token = secrets.token_urlsafe(18)
    os.makedirs(directory(), exist_ok=True)
    _purge()
    shutil.copyfile(path, report_path(token))
    with closing(get_connection()) as conn, conn:
        conn.execute("INSERT INTO web_gifts (token, lang, service, created_at) VALUES (?, ?, ?, ?)",
                     (token, lang, kind, int(time.time())))
    return token


def offer(phone: str, path: str, text: str, kind: str, lang: str | None = None) -> None:
    """Nach der Zustellung im Bot. Ein Fehler hier darf die Zustellung nie kippen."""
    if not Config.WEB_BASE_URL:
        return
    try:
        from app.services import messaging, pdf_generator

        lang = lang or pdf_generator.language_of(text)
        token = register(path, lang, kind)
        link = f"{Config.WEB_BASE_URL}/{lang}/gift/{token}"
        messaging.send_text(phone, i18n.t(lang, "gift_bot_message").format(link=link))
    except Exception:
        logger.exception("Geschenk-Link konnte nicht verschickt werden (%s)", phone)
