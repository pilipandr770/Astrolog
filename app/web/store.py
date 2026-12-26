"""Datenzugriff der Website: Kunden, Login-Links, Legungen, Tageslimits."""
import hashlib
import secrets
import time
from datetime import date
from contextlib import closing

from app.db import get_connection

LOGIN_TOKEN_SECONDS = 30 * 60


def _execute(sql: str, params=()) -> int:
    with closing(get_connection()) as conn, conn:
        return conn.execute(sql, params).rowcount


def _rows(sql: str, params=()) -> list[dict]:
    with closing(get_connection()) as conn:
        rows = [dict(row) for row in conn.execute(sql, params).fetchall()]
    for row in rows:  # ausdrücklich gewählte Sprache des Ergebnisses hat Vorrang vor der der Seite
        if row.get("result_lang"):
            row["lang"] = row["result_lang"]
    return rows


def _one(sql: str, params=()) -> dict | None:
    rows = _rows(sql, params)
    return rows[0] if rows else None


# --- Legungen -----------------------------------------------------------

def create_reading(lang: str, question: str, deck: str) -> str:
    reading_id, now = secrets.token_urlsafe(16), int(time.time())
    _execute(
        "INSERT INTO web_readings (id, lang, question, deck, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
        (reading_id, lang, question, deck, now, now),
    )
    return reading_id


def create_horoscope(lang: str, service: str, data: str) -> str:
    """Ein Horoskop beginnt mit fertig gerechneter Karte: Status "drawn" wie ein gelegtes Blatt."""
    reading_id, now = secrets.token_urlsafe(16), int(time.time())
    _execute(
        "INSERT INTO web_readings (id, service, lang, question, status, data, created_at, updated_at) "
        "VALUES (?, ?, ?, '', 'drawn', ?, ?, ?)",
        (reading_id, service, lang, data, now, now),
    )
    return reading_id


def get_reading(reading_id: str) -> dict | None:
    return _one("SELECT * FROM web_readings WHERE id = ?", (reading_id,))


def update_reading(reading_id: str, **fields) -> None:
    fields["updated_at"] = int(time.time())
    columns = ", ".join(f"{name} = ?" for name in fields)
    _execute(f"UPDATE web_readings SET {columns} WHERE id = ?", (*fields.values(), reading_id))


def move(reading_id: str, from_status: str, to_status: str) -> bool:
    """Statuswechsel nur, wenn der alte Status noch stimmt — so bearbeitet nie
    mehr als ein Thread dieselbe Zahlung oder Legung."""
    return _execute(
        "UPDATE web_readings SET status = ?, updated_at = ? WHERE id = ? AND status = ?",
        (to_status, int(time.time()), reading_id, from_status),
    ) == 1


def readings_with_status(status: str) -> list[dict]:
    return _rows("SELECT * FROM web_readings WHERE status = ?", (status,))


def readings_of(user_id: int | None, ids: list[str]) -> list[dict]:
    """Gelegte Blätter und Horoskope: die des Kontos und die aus diesem Browser."""
    marks = ", ".join("?" for _ in ids) or "NULL"
    return _rows(
        f"SELECT * FROM web_readings WHERE status != 'shuffled' AND (user_id = ? OR id IN ({marks})) "
        "ORDER BY created_at DESC",
        (user_id, *ids),
    )


def purge_unpaid(older_than_seconds: int) -> int:
    """Nicht bezahlte Legungen enthalten eine persönliche Frage — nicht aufheben."""
    return _execute(
        "DELETE FROM web_readings WHERE status IN ('shuffled', 'drawn', 'awaiting_payment') AND created_at < ?",
        (int(time.time()) - older_than_seconds,),
    )


# --- Konten ---------------------------------------------------------------

def user_for_email(email: str, lang: str) -> int:
    _execute(
        "INSERT OR IGNORE INTO web_users (email, lang, created_at) VALUES (?, ?, ?)",
        (email, lang, int(time.time())),
    )
    return _one("SELECT id FROM web_users WHERE email = ?", (email,))["id"]


def get_user(user_id: int) -> dict | None:
    return _one("SELECT * FROM web_users WHERE id = ?", (user_id,))


def find_user(email: str) -> dict | None:
    return _one("SELECT * FROM web_users WHERE email = ?", (email,))


def delete_user(user_id: int) -> list[str]:
    """Löscht Konto und Legungen, gibt die IDs der Legungen zurück (für die PDFs)."""
    ids = [r["id"] for r in _rows("SELECT id FROM web_readings WHERE user_id = ?", (user_id,))]
    user = get_user(user_id)
    _execute("DELETE FROM web_messages WHERE reading_id IN (SELECT id FROM web_readings WHERE user_id = ?)",
             (user_id,))
    _execute("DELETE FROM web_subscriptions WHERE user_id = ?", (user_id,))
    _execute("DELETE FROM web_readings WHERE user_id = ?", (user_id,))
    if user:
        _execute("DELETE FROM web_login_tokens WHERE email = ?", (user["email"],))
    _execute("DELETE FROM web_users WHERE id = ?", (user_id,))
    return ids


# --- Abos -----------------------------------------------------------------

def _insert(sql: str, params) -> int | None:
    """Id der neuen Zeile; None, wenn die Bedingung im INSERT nichts zuließ."""
    with closing(get_connection()) as conn, conn:
        cursor = conn.execute(sql, params)
        return cursor.lastrowid if cursor.rowcount == 1 else None


def create_subscription(user_id: int, plan: str, source: str, lang: str, **fields) -> int:
    fields = {"user_id": user_id, "plan": plan, "source": source, "lang": lang,
              "created_at": int(time.time()), **fields}
    return _insert(
        f"INSERT INTO web_subscriptions ({', '.join(fields)}) VALUES ({', '.join('?' for _ in fields)})",
        tuple(fields.values()),
    )


def get_subscription(subscription_id: int) -> dict | None:
    return _one("SELECT * FROM web_subscriptions WHERE id = ?", (subscription_id,))


def subscriptions_of(user_id: int) -> list[dict]:
    return _rows("SELECT * FROM web_subscriptions WHERE user_id = ? ORDER BY id DESC", (user_id,))


def subscriptions_with_status(status: str) -> list[dict]:
    return _rows("SELECT * FROM web_subscriptions WHERE status = ?", (status,))


def update_subscription(subscription_id: int, **fields) -> None:
    columns = ", ".join(f"{name} = ?" for name in fields)
    _execute(f"UPDATE web_subscriptions SET {columns} WHERE id = ?", (*fields.values(), subscription_id))


def move_subscription(subscription_id: int, from_status: str, to_status: str) -> bool:
    return _execute("UPDATE web_subscriptions SET status = ? WHERE id = ? AND status = ?",
                    (to_status, subscription_id, from_status)) == 1


# Ein mit dem Abo erstellter Bericht zählt — außer er ist endgültig gescheitert.
_COUNTS = "r.subscription_id = ? AND r.redeemed_at >= ? AND NOT (r.status = 'failed' AND r.attempts >= ?)"


def redeem(reading_id: str, subscription: dict, services: tuple, limit: int, max_attempts: int) -> bool:
    """Bezahlt eine Legung aus dem Abo; services teilen sich das Kontingent limit.
    Prüfen und Buchen in EINER Anweisung, damit zwei gleichzeitige Klicks nicht
    doppelt abheben."""
    now = int(time.time())
    marks = ", ".join("?" for _ in services)
    return _execute(
        "UPDATE web_readings SET status = 'paid', user_id = ?, subscription_id = ?, redeemed_at = ?, "
        f"updated_at = ? WHERE id = ? AND status = 'drawn' AND service IN ({marks}) AND "
        f"(SELECT COUNT(*) FROM web_readings r WHERE {_COUNTS} AND r.service IN ({marks})) < ?",
        (subscription["user_id"], subscription["id"], now, now, reading_id, *services,
         subscription["id"], subscription["period_start"], max_attempts, *services, limit),
    ) == 1


def redeemed_services(subscription: dict, max_attempts: int) -> list[str]:
    rows = _rows(f"SELECT r.service FROM web_readings r WHERE {_COUNTS}",
                 (subscription["id"], subscription["period_start"], max_attempts))
    return [row["service"] for row in rows]


# --- Rückfragen ---------------------------------------------------------------

def messages_of(reading_id: str) -> list[dict]:
    return _rows("SELECT * FROM web_messages WHERE reading_id = ? ORDER BY id", (reading_id,))


def questions_included(reading_id: str) -> int:
    return _one("SELECT COUNT(*) AS n FROM web_messages WHERE reading_id = ? AND role = 'user' "
                "AND source = 'included'", (reading_id,))["n"]


def questions_of_period(subscription: dict) -> int:
    return _one("SELECT COUNT(*) AS n FROM web_messages WHERE subscription_id = ? AND role = 'user' "
                "AND created_at >= ?", (subscription["id"], subscription["period_start"]))["n"]


def add_included_question(reading_id: str, text: str, limit: int) -> int | None:
    return _insert(
        "INSERT INTO web_messages (reading_id, role, text, source, created_at) "
        "SELECT ?, 'user', ?, 'included', ? WHERE (SELECT COUNT(*) FROM web_messages "
        "WHERE reading_id = ? AND role = 'user' AND source = 'included') < ?",
        (reading_id, text, int(time.time()), reading_id, limit),
    )


def add_subscription_question(reading_id: str, text: str, subscription: dict, limit: int) -> int | None:
    return _insert(
        "INSERT INTO web_messages (reading_id, role, text, source, subscription_id, created_at) "
        "SELECT ?, 'user', ?, 'subscription', ?, ? WHERE (SELECT COUNT(*) FROM web_messages "
        "WHERE subscription_id = ? AND role = 'user' AND created_at >= ?) < ?",
        (reading_id, text, subscription["id"], int(time.time()),
         subscription["id"], subscription["period_start"], limit),
    )


def add_answer(question_id: int, text: str) -> None:
    _execute(
        "INSERT INTO web_messages (reading_id, role, text, source, subscription_id, created_at) "
        "SELECT reading_id, 'assistant', ?, source, subscription_id, ? FROM web_messages WHERE id = ?",
        (text, int(time.time()), question_id),
    )


def delete_message(message_id: int) -> None:
    _execute("DELETE FROM web_messages WHERE id = ?", (message_id,))


def add_cancellation(name: str, email: str, kind: str, reason: str, wanted_date: str) -> None:
    _execute(
        "INSERT INTO web_cancellations (name, email, kind, reason, wanted_date, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (name, email, kind, reason, wanted_date, int(time.time())),
    )


# --- Login-Links: gespeichert wird nur der Hash, jeder gilt einmal -------

def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def create_login_token(email: str) -> str:
    token = secrets.token_urlsafe(32)
    _execute("DELETE FROM web_login_tokens WHERE expires_at < ?", (int(time.time()),))
    _execute(
        "INSERT INTO web_login_tokens (token_hash, email, expires_at) VALUES (?, ?, ?)",
        (_hash(token), email, int(time.time()) + LOGIN_TOKEN_SECONDS),
    )
    return token


def peek_login_token(token: str) -> str | None:
    row = _one(
        "SELECT email FROM web_login_tokens WHERE token_hash = ? AND expires_at >= ?",
        (_hash(token), int(time.time())),
    )
    return row["email"] if row else None


def consume_login_token(token: str) -> str | None:
    email = peek_login_token(token)
    if email and _execute("DELETE FROM web_login_tokens WHERE token_hash = ?", (_hash(token),)) == 1:
        return email
    return None


# --- Limits und Widerrufe --------------------------------------------------

def hit(key: str, limit: int) -> bool:
    """Zählt einen Vorgang für heute; False, wenn das Limit erreicht ist."""
    today = date.today().isoformat()
    with closing(get_connection()) as conn, conn:
        conn.execute("DELETE FROM web_usage WHERE day < ?", (today,))
        conn.execute("INSERT OR IGNORE INTO web_usage (key, day, count) VALUES (?, ?, 0)", (key, today))
        return conn.execute(
            "UPDATE web_usage SET count = count + 1 WHERE key = ? AND day = ? AND count < ?",
            (key, today, limit),
        ).rowcount == 1


def add_withdrawal(name: str, email: str, reference: str) -> None:
    _execute(
        "INSERT INTO web_withdrawals (name, email, reference, created_at) VALUES (?, ?, ?, ?)",
        (name, email, reference, int(time.time())),
    )
