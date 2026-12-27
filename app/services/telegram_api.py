"""
Telegram-Client — dupliziert das WhatsApp-Interface (evolution_api.py) als
zweiten Kanal für denselben Bot (siehe Chat-Diskussion "Telegram als
Duplikat-Interface"). Kontakte werden über eine eigene, mit "tg:"
präfixte ID identifiziert (siehe app/services/messaging.py) — bewusst
KEINE Verknüpfung mit WhatsApp-Telefonnummern; Telegram-Kunden bekommen
einen eigenen, unabhängigen conversation_state-Datensatz.
"""
import logging
import os

import requests
from app import webhook_auth
from app.config import Config
from app.services.evolution_api import _split_text

logger = logging.getLogger(__name__)

BASE_URL = f"https://api.telegram.org/bot{Config.TELEGRAM_BOT_TOKEN}"
FILE_BASE_URL = f"https://api.telegram.org/file/bot{Config.TELEGRAM_BOT_TOKEN}"

# Telegram erlaubt bis zu 4096 Zeichen pro Nachricht — dieselbe Chunking-
# Logik wie bei WhatsApp (_split_text aus evolution_api) reicht dafür aus,
# das WhatsApp-Limit (3500) liegt ohnehin darunter.
MAX_TEXT_LENGTH = 4096


def send_text(chat_id: str, text: str) -> list[dict]:
    """Sendet Text an Telegram. Lange Texte werden wie bei WhatsApp aufgeteilt."""
    url = f"{BASE_URL}/sendMessage"
    responses = []
    for chunk in _split_text(text, max_length=MAX_TEXT_LENGTH):
        payload = {"chat_id": chat_id, "text": chunk}
        response = requests.post(url, json=payload, timeout=20)
        response.raise_for_status()
        responses.append(response.json())
    return responses


def send_document(chat_id: str, file_path: str, filename: str, caption: str = "") -> dict:
    url = f"{BASE_URL}/sendDocument"
    with open(file_path, "rb") as f:
        files = {"document": (filename, f, "application/pdf")}
        data = {"chat_id": chat_id, "caption": caption}
        response = requests.post(url, data=data, files=files, timeout=60)
    response.raise_for_status()
    return response.json()


def send_buttons(chat_id: str, text: str, buttons: list[tuple[str, str]]) -> dict:
    """buttons: (Beschriftung, callback_data oder https-Link) — je ein Knopf pro Zeile."""
    rows = [[{"text": label, ("url" if data.startswith("https://") else "callback_data"): data}]
            for label, data in buttons]
    payload = {"chat_id": chat_id, "text": text, "reply_markup": {"inline_keyboard": rows}}
    response = requests.post(f"{BASE_URL}/sendMessage", json=payload, timeout=20)
    response.raise_for_status()
    return response.json()


def send_keyboard(chat_id: str, text: str, labels: list[str]) -> dict:
    """Feste Tastatur unter dem Eingabefeld; ein Druck schickt die Beschriftung als Text."""
    payload = {"chat_id": chat_id, "text": text, "reply_markup": {
        "keyboard": [[{"text": label} for label in labels]], "resize_keyboard": True, "is_persistent": True,
    }}
    response = requests.post(f"{BASE_URL}/sendMessage", json=payload, timeout=20)
    response.raise_for_status()
    return response.json()


def set_commands(commands: list[tuple[str, str]], language_code: str = "") -> dict:
    """Die Befehlsliste hinter dem «Menü»-Knopf von Telegram, je Sprache."""
    payload = {"commands": [{"command": name, "description": text} for name, text in commands]}
    if language_code:
        payload["language_code"] = language_code
    response = requests.post(f"{BASE_URL}/setMyCommands", json=payload, timeout=20)
    response.raise_for_status()
    return response.json()


def send_photo(chat_id: str, file_path: str, caption: str = "") -> dict:
    with open(file_path, "rb") as f:
        response = requests.post(
            f"{BASE_URL}/sendPhoto",
            data={"chat_id": chat_id, "caption": caption[:1024]},
            files={"photo": (os.path.basename(file_path), f, "image/jpeg")},
            timeout=60,
        )
    response.raise_for_status()
    return response.json()


def answer_callback(callback_id: str) -> None:
    """Beendet das Lade-Symbol auf dem gedrückten Knopf."""
    response = requests.post(f"{BASE_URL}/answerCallbackQuery", json={"callback_query_id": callback_id}, timeout=10)
    response.raise_for_status()


def get_file_download_url(file_id: str) -> str:
    """
    Telegram-Mediendateien sind (anders als WhatsApp/Evolution) NICHT Ende-
    zu-Ende-verschlüsselt — ein einfacher zweistufiger Abruf (getFile ->
    file_path) liefert eine direkt herunterladbare URL, ganz ohne
    Entschlüsselung wie bei evolution_api.get_media_base64().
    """
    response = requests.get(f"{BASE_URL}/getFile", params={"file_id": file_id}, timeout=20)
    response.raise_for_status()
    file_path = response.json()["result"]["file_path"]
    return f"{FILE_BASE_URL}/{file_path}"


def extract_incoming_message(update: dict) -> dict | None:
    """
    Parst ein Telegram-Update (Webhook-Body) in dasselbe vereinfachte Format
    wie evolution_api.extract_incoming_message() — siehe dort für die
    Feldbedeutung. phone ist hier die Chat-ID mit "tg:"-Prefix (siehe
    app/services/messaging.py), damit sie sich nie mit einer echten
    WhatsApp-Telefonnummer überschneiden kann.
    """
    try:
        callback = update.get("callback_query")
        if callback:
            return {
                "phone": f"tg:{callback['message']['chat']['id']}", "type": "button",
                "content": callback.get("data") or "", "callback_id": callback["id"],
                "message_id": f"cb{callback['id']}", "timestamp": None,
            }

        message = update.get("message") or update.get("edited_message")
        if not message:
            return None

        chat_id = message["chat"]["id"]
        phone = f"tg:{chat_id}"
        message_id = message.get("message_id")
        timestamp = message.get("date")

        if "text" in message:
            return {
                "phone": phone, "type": "text", "content": message["text"],
                "message_id": message_id, "timestamp": timestamp,
            }

        if "voice" in message:
            return {
                "phone": phone,
                "type": "audio",
                "file_id": message["voice"]["file_id"],
                "message_id": message_id, "timestamp": timestamp,
            }

        logger.warning(
            "Unbekannter Telegram-Update-Typ, ignoriert. message-Keys: %s",
            list(message.keys()),
        )
        return None
    except (KeyError, AttributeError):
        logger.exception("Telegram-Update konnte nicht geparst werden: %s", str(update)[:1500])
        return None


def set_webhook(url: str) -> dict:
    payload = {"url": url, "secret_token": webhook_auth.secret("telegram")}
    response = requests.post(f"{BASE_URL}/setWebhook", json=payload, timeout=20)
    response.raise_for_status()
    return response.json()


def get_me() -> dict:
    """Stammdaten des Bots (u.a. username)."""
    response = requests.get(f"{BASE_URL}/getMe", timeout=15)
    response.raise_for_status()
    return response.json().get("result") or {}


def get_webhook_info() -> dict:
    """Aktuell registrierter Webhook inkl. Warteschlange und letztem Fehler."""
    response = requests.get(f"{BASE_URL}/getWebhookInfo", timeout=15)
    response.raise_for_status()
    return response.json().get("result") or {}
