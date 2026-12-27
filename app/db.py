import sqlite3
import os
from app.config import Config

SCHEMA = """
CREATE TABLE IF NOT EXISTS conversations (
    phone TEXT PRIMARY KEY,
    state TEXT NOT NULL DEFAULT 'new',
    birth_date TEXT,
    birth_time TEXT,
    birth_place TEXT,
    birth_lat REAL,
    birth_lon REAL,
    birth_tz TEXT,
    paid INTEGER DEFAULT 0,
    stripe_session_id TEXT,
    -- Sprachsignal für Teaser/Bericht (claude_service.py) — language_hint
    -- kommt von Whisper (Sprachnachricht, explizite Erkennung, hat Vorrang),
    -- language_sample ist eine Textprobe der ersten Nutzernachricht als
    -- Fallback für Claude zur eigenen Spracherkennung.
    language_hint TEXT,
    language_sample TEXT,
    -- Ausdrücklich gewählte Sprache (Name, z.B. "Englisch"), hat Vorrang vor Hint/Sample (Felix-Website)
    language TEXT,
    -- Gewünschter Ton der Auswertung, siehe claude_service.STYLE_PRESETS
    style TEXT,
    -- Gewählte astrologische Methode ("lal_kitab" oder "jyotish") — wird
    -- von Rolle 1 (Verkaufsberater, dialog_manager._handle_sales_chat)
    -- über das start_intake-Tool erfasst und bestimmt den kompletten
    -- weiteren Pfad (Teaser/Bericht/PDF/Coach) — siehe docs/TODO.md Punkt 10.
    astro_method TEXT,
    -- JSON-Liste der bisherigen Verkaufsgespräch-Turns (siehe
    -- dialog_manager._handle_sales_chat) — nötig, damit Claude über
    -- mehrere Nachrichten hinweg Kontext behält, bevor die strukturierte
    -- Datenerfassung beginnt. Wird beim Übergang zu awaiting_date/bei
    -- Reset wieder geleert.
    sales_chat_history TEXT,
    -- Text der zuletzt an den Kunden gesendeten Auswertung (siehe
    -- report_generator.py) — Grundlage für die Nachbetreuung (dritte Rolle:
    -- Astrologe/Coach, dialog_manager._handle_post_report_chat), damit
    -- Rückfragen konsistent zum tatsächlich gelesenen Bericht beantwortet
    -- werden, statt die Karte neu zu interpretieren.
    last_interpretation TEXT,
    -- JSON-Liste der Nachbetreuungs-Turns, analog sales_chat_history.
    post_report_chat_history TEXT,
    -- Letzter durch den Monats-Kalender abgedeckter Tag (ISO-Datum) — der
    -- Coach (dritte Rolle) nutzt das, um ehrlich zu wissen, wann die
    -- aktuelle Auswertung "ausläuft", statt zu raten.
    report_calendar_end_date TEXT,
    -- Checkpoint für den Nachhol-Sync (app/services/catchup.py): Zeitstempel
    -- (Unix-Sekunden) und Evolution-Message-ID der zuletzt erfolgreich
    -- verarbeiteten EINGEHENDEN Nachricht dieser Nummer — wird sowohl vom
    -- Live-Webhook-Pfad als auch vom Nachhol-Sync selbst aktualisiert, damit
    -- keine Nachricht doppelt verarbeitet wird.
    last_processed_message_ts INTEGER,
    last_processed_message_id TEXT,
    -- Wann der KI-Hinweis gezeigt wurde (einmal pro Kontakt, EU AI Act Art. 50).
    ai_notice_at TEXT,
    -- Tarot: Frage, gemischter Stapel und die gezogenen 10 Karten (JSON)
    tarot_question TEXT,
    tarot_deck TEXT,
    tarot_spread TEXT,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT DEFAULT CURRENT_TIMESTAMP
);

-- Admin-editierbare Einstellungen (z.B. zusätzliche Anweisungen für Claude),
-- siehe app/models/settings.py und app/routes/admin.py
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT
);

-- Bezahlte Berichte aus dem Bot: «Meine Bestellungen» (app/models/orders.py)
CREATE TABLE IF NOT EXISTS bot_orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    phone TEXT NOT NULL,
    service TEXT NOT NULL,
    context TEXT NOT NULL,
    data TEXT,
    history TEXT,
    questions INTEGER NOT NULL DEFAULT 0,
    created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS bot_orders_phone ON bot_orders (phone);

-- Website (app/web): Kunden, Login-Links, Legungen, Tageslimits, Widerrufe
CREATE TABLE IF NOT EXISTS web_users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    email TEXT NOT NULL UNIQUE,
    lang TEXT,
    created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS web_login_tokens (
    token_hash TEXT PRIMARY KEY,
    email TEXT NOT NULL,
    expires_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS web_readings (
    id TEXT PRIMARY KEY,
    service TEXT NOT NULL DEFAULT 'tarot',
    data TEXT,
    user_id INTEGER,
    lang TEXT NOT NULL,
    question TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'shuffled',
    deck TEXT,
    spread TEXT,
    teaser TEXT,
    interpretation TEXT,
    stripe_session_id TEXT,
    consent_at INTEGER,
    price_cents INTEGER,
    attempts INTEGER NOT NULL DEFAULT 0,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);
-- Berichte aus dem Bot, die sich als Geschenk gestalten lassen (app/services/gift.py)
CREATE TABLE IF NOT EXISTS web_gifts (
    token TEXT PRIMARY KEY,
    lang TEXT NOT NULL,
    service TEXT NOT NULL,
    created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS web_usage (
    key TEXT NOT NULL,
    day TEXT NOT NULL,
    count INTEGER NOT NULL,
    PRIMARY KEY (key, day)
);
-- Abos (app/web/membership.py): source "stripe" oder "grant" (vom Betreiber vergeben)
CREATE TABLE IF NOT EXISTS web_subscriptions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    plan TEXT NOT NULL,
    source TEXT NOT NULL,
    lang TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    stripe_session_id TEXT,
    stripe_subscription_id TEXT,
    period_start INTEGER NOT NULL DEFAULT 0,
    period_end INTEGER NOT NULL DEFAULT 0,
    cancel_at_end INTEGER NOT NULL DEFAULT 0,
    price_cents INTEGER,
    consent_at INTEGER,
    checked_at INTEGER NOT NULL DEFAULT 0,
    created_at INTEGER NOT NULL
);
-- Rückfragen zu einem Bericht; source sagt, aus welchem Kontingent die Frage kam
CREATE TABLE IF NOT EXISTS web_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    reading_id TEXT NOT NULL,
    role TEXT NOT NULL,
    text TEXT NOT NULL,
    source TEXT NOT NULL,
    subscription_id INTEGER,
    created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS web_messages_reading ON web_messages (reading_id);
CREATE TABLE IF NOT EXISTS web_cancellations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    email TEXT NOT NULL,
    kind TEXT NOT NULL,
    reason TEXT,
    wanted_date TEXT,
    created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS web_withdrawals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    email TEXT NOT NULL,
    reference TEXT,
    created_at INTEGER NOT NULL
);
"""


def get_connection():
    os.makedirs(os.path.dirname(Config.DATABASE_PATH) or ".", exist_ok=True)
    conn = sqlite3.connect(Config.DATABASE_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def _ensure_column(conn, table: str, column: str, coltype: str) -> None:
    """
    Für bereits existierende SQLite-Dateien: CREATE TABLE IF NOT EXISTS
    fügt bei einer schon vorhandenen Tabelle KEINE neuen Spalten hinzu.
    Diese Migration holt das idempotent nach (z.B. beim Hinzufügen von
    language_hint/language_sample/style zu einer bereits laufenden
    Installation).
    """
    existing = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}
    if column not in existing:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {coltype}")


def init_db():
    conn = get_connection()
    conn.executescript(SCHEMA)
    _ensure_column(conn, "conversations", "language_hint", "TEXT")
    _ensure_column(conn, "conversations", "language_sample", "TEXT")
    _ensure_column(conn, "conversations", "language", "TEXT")
    _ensure_column(conn, "conversations", "style", "TEXT")
    _ensure_column(conn, "conversations", "astro_method", "TEXT")
    _ensure_column(conn, "conversations", "sales_chat_history", "TEXT")
    _ensure_column(conn, "conversations", "last_interpretation", "TEXT")
    _ensure_column(conn, "conversations", "post_report_chat_history", "TEXT")
    _ensure_column(conn, "conversations", "report_calendar_end_date", "TEXT")
    _ensure_column(conn, "conversations", "last_processed_message_ts", "INTEGER")
    _ensure_column(conn, "conversations", "last_processed_message_id", "TEXT")
    _ensure_column(conn, "conversations", "ai_notice_at", "TEXT")
    for column in ("tarot_question", "tarot_deck", "tarot_spread"):
        _ensure_column(conn, "conversations", column, "TEXT")
    # Menü: Name für die Numerologie, Bericht der laufenden Rückfragen, Zahlen-Knöpfe (WhatsApp)
    _ensure_column(conn, "conversations", "full_name", "TEXT")
    _ensure_column(conn, "conversations", "current_order", "INTEGER")
    _ensure_column(conn, "conversations", "menu_options", "TEXT")
    _ensure_column(conn, "web_readings", "result_lang", "TEXT")
    _ensure_column(conn, "web_readings", "service", "TEXT NOT NULL DEFAULT 'tarot'")
    _ensure_column(conn, "web_readings", "data", "TEXT")
    # mit einem Abo erstellt: welches und wann (zählt für das Monatskontingent)
    _ensure_column(conn, "web_readings", "subscription_id", "INTEGER")
    _ensure_column(conn, "web_readings", "redeemed_at", "INTEGER")
    # seit wann der Bericht fertig ist: ab da läuft die Chat-Zeit
    _ensure_column(conn, "web_readings", "ready_at", "INTEGER")
    conn.commit()
    conn.close()
