import os
from dotenv import load_dotenv

load_dotenv()


class Config:
    SECRET_KEY = os.getenv("SECRET_KEY", "dev")
    DATABASE_PATH = os.getenv("DATABASE_PATH", "./data/bot.db")

    EVOLUTION_API_URL = os.getenv("EVOLUTION_API_URL", "")
    EVOLUTION_API_KEY = os.getenv("EVOLUTION_API_KEY", "")
    EVOLUTION_INSTANCE_NAME = os.getenv("EVOLUTION_INSTANCE_NAME", "")

    ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "")
    ANTHROPIC_MODEL = os.getenv("ANTHROPIC_MODEL", "claude-sonnet-4-6")

    OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "")
    WHISPER_MODE = os.getenv("WHISPER_MODE", "api")

    GEOCODING_USER_AGENT = os.getenv("GEOCODING_USER_AGENT", "whatsapp-astrologer-bot")

    # Publiker Server-URL — nur relevant, falls ihr /payment/success und
    # /payment/cancel selbst hostet (siehe routes/payment_pages.py). Im
    # Standardfall (kein Domain/Tunnel, siehe BOT_WHATSAPP_NUMBER unten)
    # wird stattdessen ein wa.me-Link verwendet und diese Variable bleibt
    # ungenutzt.
    APP_BASE_URL = os.getenv("APP_BASE_URL", "")

    # Telefonnummer des Bots im internationalen Format ohne "+"/Leerzeichen
    # (z.B. "4915123456789") — Stripe success_url/cancel_url führen den
    # Nutzer nach der Zahlung per wa.me-Link direkt zurück in den
    # WhatsApp-Chat, ganz ohne eigene öffentlich erreichbare Seite.
    BOT_WHATSAPP_NUMBER = os.getenv("BOT_WHATSAPP_NUMBER", "")

    EPHE_PATH = os.getenv("EPHE_PATH", "./ephe")

    # Interne API für Felix (felix.andrii-it.de) — ohne Token abgeschaltet.
    FELIX_API_TOKEN = os.getenv("FELIX_API_TOKEN", "")

    STRIPE_SECRET_KEY = os.getenv("STRIPE_SECRET_KEY", "")
    # Voriges Stripe-Konto, nur noch zum Lesen: Umsätze von früher und damals
    # verschickte Zahlungslinks. Leer, wenn nie das Konto gewechselt wurde.
    STRIPE_OLD_SECRET_KEY = os.getenv("STRIPE_OLD_SECRET_KEY", "")
    STRIPE_WEBHOOK_SECRET = os.getenv("STRIPE_WEBHOOK_SECRET", "")
    STRIPE_PRICE_ID = os.getenv("STRIPE_PRICE_ID", "")
    REPORT_PRICE_EUR = os.getenv("REPORT_PRICE_EUR", "9.99")

    # Kontakte, die nichts bezahlen (Betreiber, Tests): "tg:123,49151…,name@example.org".
    # Auf der Website gilt das nur für angemeldete Konten.
    FREE_CONTACTS = frozenset(
        p.strip().lower() for p in os.getenv("FREE_CONTACTS", "").split(",") if p.strip()
    )

    # Tarot-Legung (app/services/tarot.py). Aus für alle, solange nicht
    # freigeschaltet; TAROT_PREVIEW_PHONES ("tg:123,49151…") darf vorab testen.
    TAROT_ENABLED = os.getenv("TAROT_ENABLED", "false").lower() == "true"
    TAROT_PREVIEW_PHONES = frozenset(
        p.strip() for p in os.getenv("TAROT_PREVIEW_PHONES", "").split(",") if p.strip()
    )
    TAROT_PRICE_EUR = os.getenv("TAROT_PRICE_EUR") or REPORT_PRICE_EUR
    # leer: wie ein Horoskop
    NUMEROLOGY_PRICE_EUR = os.getenv("NUMEROLOGY_PRICE_EUR", "")

    # Abos (app/web/membership.py). Ohne Preis wird ein Tarif nicht verkauft.
    SUB_SUPPORT_PRICE_EUR = os.getenv("SUB_SUPPORT_PRICE_EUR", "5")
    SUB_TAROT_PRICE_EUR = os.getenv("SUB_TAROT_PRICE_EUR", "9")
    SUB_ALL_PRICE_EUR = os.getenv("SUB_ALL_PRICE_EUR", "19")
    # Jede Antwort der KI kostet Geld: Fragen je Abo-Monat und je Einzelbericht,
    # dazu eine Obergrenze für die ganze Website und Tag.
    SUB_SUPPORT_MESSAGES = int(os.getenv("SUB_SUPPORT_MESSAGES", "30"))
    SUB_TAROT_MESSAGES = int(os.getenv("SUB_TAROT_MESSAGES", "30"))
    SUB_ALL_MESSAGES = int(os.getenv("SUB_ALL_MESSAGES", "100"))
    # Chat zu einem einzeln bezahlten Bericht: Tage ab Fertigstellung und Fragen
    CHAT_TAROT_DAYS = int(os.getenv("CHAT_TAROT_DAYS", "3"))
    CHAT_TAROT_QUESTIONS = int(os.getenv("CHAT_TAROT_QUESTIONS", "5"))
    CHAT_REPORT_DAYS = int(os.getenv("CHAT_REPORT_DAYS", "30"))
    CHAT_REPORT_QUESTIONS = int(os.getenv("CHAT_REPORT_QUESTIONS", "20"))
    CONSULT_PER_DAY = int(os.getenv("CONSULT_PER_DAY", "500"))

    # --- Website (web_app.py, app/web/) ---
    # Öffentliche Adresse; Zahlungs-Rücksprung und Login-Links werden NUR
    # daraus gebaut, nie aus dem Host-Header der Anfrage.
    WEB_BASE_URL = os.getenv("WEB_BASE_URL", "").rstrip("/")
    # Verkauf erst einschalten, wenn Rechtstexte geprüft und E-Mail eingerichtet sind.
    WEB_SALES_ENABLED = os.getenv("WEB_SALES_ENABLED", "false").lower() == "true"
    # Nur für die lokale Entwicklung: Login-Link auf der Seite statt per E-Mail.
    WEB_DEV_MODE = os.getenv("WEB_DEV_MODE", "false").lower() == "true"
    # Kostenlose Kostproben kosten je eine API-Anfrage.
    WEB_TEASERS_PER_IP_PER_DAY = int(os.getenv("WEB_TEASERS_PER_IP_PER_DAY", "5"))
    WEB_TEASERS_PER_DAY = int(os.getenv("WEB_TEASERS_PER_DAY", "200"))
    # Name, Anschrift und E-Mail des Anbieters für Widerrufsbelehrung und AGB
    LEGAL_OPERATOR = os.getenv("LEGAL_OPERATOR", "")
    LEGAL_TAX_NOTE = os.getenv("LEGAL_TAX_NOTE", "")
    SMTP_HOST = os.getenv("SMTP_HOST", "")
    SMTP_PORT = int(os.getenv("SMTP_PORT", "465"))
    SMTP_USER = os.getenv("SMTP_USER", "")
    SMTP_PASSWORD = os.getenv("SMTP_PASSWORD", "")
    MAIL_FROM = os.getenv("MAIL_FROM", "")
    # Wohin Widerrufe, Kündigungen und Störungsmeldungen gehen; leer = MAIL_FROM
    OPERATOR_EMAIL = os.getenv("OPERATOR_EMAIL", "")

    # Kleines, günstiges Modell für die Übersetzung der festen Bot-Texte in
    # die Sprache des Kunden (app/services/translator.py).
    TRANSLATE_MODEL = os.getenv("TRANSLATE_MODEL", "claude-haiku-4-5")

    # --- Admin-Oberfläche (app/routes/admin.py, admin_app.py) ---
    # Läuft als eigener Prozess auf einem separaten Port, der NICHT
    # öffentlich veröffentlicht werden soll (siehe docker-compose.yml —
    # nur an 127.0.0.1 gebunden, Zugriff via SSH-Tunnel). Passwort trotzdem
    # als zweite Absicherungsebene.
    ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "")
    ADMIN_PORT = int(os.getenv("ADMIN_PORT", "5001"))
    # URL des eingebauten Evolution-API-Managers (QR-Code zum Verbinden/
    # Wechseln der WhatsApp-Nummer) — wird in der Admin-Oberfläche verlinkt.
    EVOLUTION_MANAGER_URL = os.getenv("EVOLUTION_MANAGER_URL", "")

    # Intervall für das Payment-Polling (statt Webhook, siehe payment_poller.py)
    PAYMENT_POLL_INTERVAL_SECONDS = int(os.getenv("PAYMENT_POLL_INTERVAL_SECONDS", "90"))
    # Bei gunicorn mit mehreren Workern würde jeder Worker einen eigenen
    # Poller-Thread starten (doppelte/mehrfache Nachrichten!). Auf "false"
    # setzen und den Poller stattdessen separat starten (siehe
    # payment_poller.py, `python -m app.services.payment_poller`), sobald
    # mehr als 1 Worker verwendet wird.
    ENABLE_INPROCESS_PAYMENT_POLLER = os.getenv("ENABLE_INPROCESS_PAYMENT_POLLER", "true").lower() == "true"

    # Nachhol-Sync für verpasste Nachrichten (siehe app/services/catchup.py) —
    # ausgelöst durch das CONNECTION_UPDATE-Webhook-Event, wenn die
    # WhatsApp-Verbindung wieder auf "open" wechselt (nicht periodisch).
    ENABLE_CATCHUP_SYNC = os.getenv("ENABLE_CATCHUP_SYNC", "true").lower() == "true"
    # Schutz gegen zu häufige Läufe, falls die Verbindung kurz hintereinander
    # mehrfach flattert (mehrere CONNECTION_UPDATE-Events in Folge).
    CATCHUP_MIN_INTERVAL_SECONDS = int(os.getenv("CATCHUP_MIN_INTERVAL_SECONDS", "60"))

    # Telegram als zweiter, unabhängiger Kanal (siehe app/services/telegram_api.py,
    # app/services/messaging.py) — eigener conversation_state pro Chat-ID
    # ("tg:<chat_id>"), keine Verknüpfung mit WhatsApp-Kontakten.
    TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
    # Bot-Username ohne "@" (z.B. "MeinAstroBot") — für den t.me-Redirect-Link
    # nach Stripe Checkout (siehe dialog_manager._payment_redirect_urls()).
    TELEGRAM_BOT_USERNAME = os.getenv("TELEGRAM_BOT_USERNAME", "")
