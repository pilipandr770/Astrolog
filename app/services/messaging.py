"""
Dünner Dispatcher, der WhatsApp (evolution_api) und Telegram (telegram_api)
hinter einer gemeinsamen send_text/send_document-Signatur vereint (siehe
Chat-Diskussion "Telegram als Duplikat-Interface"). dialog_manager,
report_generator und payment_poller rufen ausschließlich diese Funktionen
auf, nie evolution_api/telegram_api direkt zum Senden — Telegram-Kontakte
werden an ihrer "tg:"-ID erkannt (siehe telegram_api.extract_incoming_message).

Feste Texte werden in die Sprache des Kunden übersetzt (translator.py);
Texte, die Claude schon in seiner Sprache geschrieben hat, kommen mit
localize=False.
"""
from app.db import get_connection
from app.services import evolution_api, telegram_api, translator

TELEGRAM_PREFIX = "tg:"


def is_telegram(phone: str) -> bool:
    return phone.startswith(TELEGRAM_PREFIX)


def _telegram_chat_id(phone: str) -> str:
    return phone[len(TELEGRAM_PREFIX):]


def _localized(phone: str, text: str, localize: bool) -> str:
    if not localize or not text:
        return text
    try:
        conn = get_connection()
        row = conn.execute("SELECT language, language_hint, language_sample FROM conversations WHERE phone = ?",
                           (phone,)).fetchone()
        conn.close()
    except Exception:
        return text
    return translator.localize(dict(row) if row else None, text)


def send_text(phone: str, text: str, localize: bool = True) -> list[dict]:
    text = _localized(phone, text, localize)
    if is_telegram(phone):
        return telegram_api.send_text(_telegram_chat_id(phone), text)
    return evolution_api.send_text(phone, text)


def send_buttons(phone: str, text: str, buttons: list[tuple[str, str]], localize: bool = True) -> None:
    """
    buttons: (Beschriftung, Kennung oder https-Link). Telegram zeigt echte
    Knöpfe. WhatsApp hat über Evolution keine zuverlässigen Knöpfe — dort
    nummerierte Zeilen, der Kunde antwortet mit der Zahl; Links stehen aus.
    """
    text = _localized(phone, text, localize)
    labels = [_localized(phone, label, localize) for label, _ in buttons]
    if is_telegram(phone):
        telegram_api.send_buttons(
            _telegram_chat_id(phone), text, [(label, data) for label, (_, data) in zip(labels, buttons)]
        )
        return
    lines, number = [], 0
    for label, (_, data) in zip(labels, buttons):
        if data.startswith("https://"):
            lines.append(f"{label}: {data}")
        else:
            number += 1
            lines.append(f"{number}️⃣ {label}")
    evolution_api.send_text(phone, "\n".join([text, "", *lines]))


def send_keyboard(phone: str, text: str, labels: list[str]) -> None:
    """Text mit fester Tastatur (Telegram); WhatsApp bekommt nur den Text."""
    if is_telegram(phone):
        telegram_api.send_keyboard(_telegram_chat_id(phone), text, labels)
    else:
        evolution_api.send_text(phone, text)


def send_image(phone: str, file_path: str, caption: str = "") -> dict:
    """caption wird unverändert gesendet (enthält wörtliche Buchzitate)."""
    if is_telegram(phone):
        return telegram_api.send_photo(_telegram_chat_id(phone), file_path, caption)
    return evolution_api.send_image(phone, file_path, caption)


def send_document(phone: str, file_path: str, filename: str, caption: str = "", localize: bool = True) -> dict:
    caption = _localized(phone, caption, localize)
    if is_telegram(phone):
        return telegram_api.send_document(_telegram_chat_id(phone), file_path, filename, caption)
    return evolution_api.send_document(phone, file_path, filename, caption)
