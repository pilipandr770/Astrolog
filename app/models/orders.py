"""
Bezahlte Berichte aus dem Bot: «Meine Bestellungen». Jede Zeile behält eine
Kopie des PDF und den Berichtstext für Rückfragen; nach KEEP_DAYS wird beides
gelöscht (siehe Datenschutzerklärung).

Alle Zugriffe gehen über (phone, id): niemand erreicht einen fremden Bericht,
auch wenn er eine Knopf-Kennung nachbaut.
"""
import json
import os
import shutil
import time
from contextlib import closing

from app.config import Config
from app.db import get_connection

KEEP_DAYS = 365


def directory() -> str:
    return os.path.join(os.path.dirname(os.path.abspath(Config.DATABASE_PATH)), "reports", "orders")


def pdf_path(order_id: int) -> str:
    return os.path.join(directory(), f"{order_id}.pdf")


def add(phone: str, service: str, path: str, context: str, data: dict) -> int:
    """data: Angaben, mit denen der Bericht entstand (für Rückfragen zu «heute»)."""
    purge()
    os.makedirs(directory(), exist_ok=True)
    with closing(get_connection()) as conn, conn:
        order_id = conn.execute(
            "INSERT INTO bot_orders (phone, service, context, data, created_at) VALUES (?, ?, ?, ?, ?)",
            (phone, service, context, json.dumps(data), int(time.time())),
        ).lastrowid
        shutil.copyfile(path, pdf_path(order_id))
    return order_id


def get(phone: str, order_id: int) -> dict | None:
    with closing(get_connection()) as conn:
        row = conn.execute("SELECT * FROM bot_orders WHERE id = ? AND phone = ?", (order_id, phone)).fetchone()
    return dict(row) if row else None


def list_for(phone: str, limit: int = 10) -> list[dict]:
    purge()
    with closing(get_connection()) as conn:
        rows = conn.execute("SELECT * FROM bot_orders WHERE phone = ? ORDER BY created_at DESC, id DESC LIMIT ?",
                            (phone, limit)).fetchall()
    return [dict(row) for row in rows]


def count_question(order_id: int, history: str) -> None:
    with closing(get_connection()) as conn, conn:
        conn.execute("UPDATE bot_orders SET questions = questions + 1, history = ? WHERE id = ?",
                     (history, order_id))


def _remove(conn, order_id: int) -> None:
    if os.path.exists(pdf_path(order_id)):
        os.remove(pdf_path(order_id))
    conn.execute("DELETE FROM bot_orders WHERE id = ?", (order_id,))


def delete(phone: str, order_id: int) -> bool:
    if not get(phone, order_id):
        return False
    with closing(get_connection()) as conn, conn:
        _remove(conn, order_id)
    return True


def purge() -> None:
    with closing(get_connection()) as conn, conn:
        old = conn.execute("SELECT id FROM bot_orders WHERE created_at < ?",
                           (int(time.time()) - KEEP_DAYS * 86400,)).fetchall()
        for row in old:
            _remove(conn, row["id"])
