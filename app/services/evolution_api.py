"""
Клиент для Evolution API — отправка текстовых сообщений и документов
в WhatsApp. Сигнатуры соответствуют типовому Evolution API v2 REST,
НО ПРОВЕРЬ версию своего контейнера на Hostinger — эндпоинты и формат
payload могли отличаться между версиями Evolution API.
"""
import base64
import logging
import os

import requests
from app import webhook_auth
from app.config import Config

logger = logging.getLogger(__name__)

BASE_URL = Config.EVOLUTION_API_URL.rstrip("/")
INSTANCE = Config.EVOLUTION_INSTANCE_NAME

HEADERS = {
    "apikey": Config.EVOLUTION_API_KEY,
    "Content-Type": "application/json",
}

# WhatsApp-Textnachrichten sind praktisch auf ~4096 Zeichen begrenzt (WhatsApp
# Business API / Baileys) — mit Sicherheitsabstand, damit lange Claude-Antworten
# (Sales-Chat, Teaser, Coach) nicht mitten im Satz abgeschnitten werden.
MAX_TEXT_LENGTH = 3500


def _find_split_point(text: str, max_length: int) -> int:
    """
    Sucht die beste Trennstelle innerhalb der ersten max_length Zeichen —
    bevorzugt Absatz-, dann Zeilenumbruch, dann Satzende, zuletzt Wortgrenze.
    Wird nur akzeptiert, wenn sie nicht zu früh liegt (sonst lieber hart am
    Limit schneiden, als eine winzige erste Nachricht zu erzeugen).
    """
    window = text[:max_length]
    for separator in ("\n\n", "\n", ". ", " "):
        idx = window.rfind(separator)
        if idx >= max_length * 0.5:
            return idx + len(separator)
    return max_length


def _split_text(text: str, max_length: int = MAX_TEXT_LENGTH) -> list[str]:
    """Teilt langen Text in mehrere WhatsApp-taugliche Nachrichten-Chunks."""
    if len(text) <= max_length:
        return [text]

    chunks = []
    remaining = text
    while len(remaining) > max_length:
        split_at = _find_split_point(remaining, max_length)
        chunks.append(remaining[:split_at].rstrip())
        remaining = remaining[split_at:].lstrip()
    if remaining:
        chunks.append(remaining)
    return chunks


def send_text(phone: str, text: str) -> list[dict]:
    """
    Sendet Text an WhatsApp. Lange Texte werden automatisch in mehrere
    Nachrichten aufgeteilt (siehe _split_text) statt vom Empfänger
    abgeschnitten zu werden — Chunks gehen sequenziell raus, damit die
    Reihenfolge beim Empfänger erhalten bleibt.
    """
    url = f"{BASE_URL}/message/sendText/{INSTANCE}"
    responses = []
    for chunk in _split_text(text):
        payload = {"number": phone, "text": chunk}
        response = requests.post(url, json=payload, headers=HEADERS, timeout=20)
        response.raise_for_status()
        responses.append(response.json())
    return responses


def send_document(phone: str, file_path: str, filename: str, caption: str = "") -> dict:
    url = f"{BASE_URL}/message/sendMedia/{INSTANCE}"
    with open(file_path, "rb") as f:
        file_b64 = base64.b64encode(f.read()).decode("utf-8")

    payload = {
        "number": phone,
        "mediatype": "document",
        "mimetype": "application/pdf",
        "media": file_b64,
        "fileName": filename,
        "caption": caption,
    }
    response = requests.post(url, json=payload, headers=HEADERS, timeout=60)
    response.raise_for_status()
    return response.json()


def send_image(phone: str, file_path: str, caption: str = "") -> dict:
    with open(file_path, "rb") as f:
        file_b64 = base64.b64encode(f.read()).decode("utf-8")
    payload = {
        "number": phone, "mediatype": "image", "mimetype": "image/jpeg", "media": file_b64,
        "fileName": os.path.basename(file_path), "caption": caption,
    }
    response = requests.post(f"{BASE_URL}/message/sendMedia/{INSTANCE}", json=payload, headers=HEADERS, timeout=60)
    response.raise_for_status()
    return response.json()


def get_media_base64(message_key: dict) -> dict:
    """
    Holt das ENTSCHLÜSSELTE Medium einer Nachricht als Base64 über
    Evolution API (/chat/getBase64FromMediaMessage). Wichtig: die URL im
    Webhook zeigt auf mmg.whatsapp.net/...enc — das ist die Ende-zu-Ende-
    verschlüsselte Datei, ein direkter Download liefert unbrauchbare Bytes
    (OpenAI antwortet dann mit 'Invalid file format'). Nur Evolution selbst
    besitzt die Schlüssel zum Entschlüsseln.

    Rückgabe (Evolution v2): {"mediaType": ..., "mimetype": ..., "base64": ...}
    """
    url = f"{BASE_URL}/chat/getBase64FromMediaMessage/{INSTANCE}"
    payload = {"message": {"key": message_key}, "convertToMp4": False}
    response = requests.post(url, json=payload, headers=HEADERS, timeout=60)
    response.raise_for_status()
    return response.json()


def extract_incoming_message(webhook_payload: dict) -> dict | None:
    """
    Парсит вебхук от Evolution API (или синтетический payload той же формы
    из app.services.catchup — см. там) в упрощённый формат.

    phone: bevorzugt key.remoteJidAlt (die echte Telefonnummer-JID), falls
    vorhanden — WhatsApp adressiert manche eingehenden Nachrichten über eine
    private "LID" (z.B. "33457828802813@lid") statt der Telefonnummer;
    remoteJidAlt liefert in dem Fall die zugehörige echte Nummer, damit die
    Nachricht demselben conversation_state-Datensatz zugeordnet wird wie
    frühere Nachrichten dieses Kontakts (sonst würde fälschlich ein neuer
    Kontakt/State angelegt).

    message_id/timestamp: für den Nachhol-Sync-Checkpoint (siehe
    dialog_manager.handle_message, conversations.last_processed_message_ts).

    Unbekannte/nicht behandelte Payloads werden NICHT stillschweigend
    verworfen, sondern mit WARNING geloggt (siehe run.py — ohne
    logging.basicConfig dort gingen solche Meldungen bisher komplett
    verloren) — nötig, um z.B. abweichende audioMessage-Formate oder
    andere Webhook-Event-Typen (nicht nur messages.upsert) überhaupt
    diagnostizieren zu können, statt dass der Bot einfach "nicht antwortet".
    """
    try:
        data = webhook_payload.get("data") or {}
        key = data.get("key") or {}
        message = data.get("message") or {}
        phone = (key.get("remoteJidAlt") or key.get("remoteJid", "")).split("@")[0]
        message_id = key.get("id")
        timestamp = data.get("messageTimestamp")

        if key.get("fromMe"):
            # Echo der eigenen ausgehenden Nachrichten (Evolution schickt
            # messages.upsert auch dafür) — kein Nutzer-Input, ignorieren.
            return None

        if "conversation" in message:
            return {
                "phone": phone, "type": "text", "content": message["conversation"],
                "message_id": message_id, "timestamp": timestamp,
            }

        if "audioMessage" in message:
            return {
                "phone": phone,
                "type": "audio",
                # media_url ist die E2E-verschlüsselte WhatsApp-URL — nur als
                # Debug-Info behalten. Zum Transkribieren message_key an
                # get_media_base64() geben (siehe dialog_manager._extract_text).
                "media_url": message["audioMessage"].get("url"),
                "message_key": key,
                "message_id": message_id, "timestamp": timestamp,
            }

        logger.warning(
            "Unbekannter Webhook-Payload-Typ, ignoriert. message-Keys: %s | voller Payload (gekürzt): %s",
            list(message.keys()), str(webhook_payload)[:1500],
        )
        return None
    except (KeyError, AttributeError):
        logger.exception("Webhook-Payload konnte nicht geparst werden: %s", str(webhook_payload)[:1500])
        return None


def find_chats() -> list[dict]:
    """
    Liste aller Chats dieser Instanz (Evolution v2 /chat/findChats) — für
    app.services.catchup, um beim Nachhol-Sync auch brandneue Kontakte zu
    entdecken, die conversation_state noch gar nicht kennt.
    """
    url = f"{BASE_URL}/chat/findChats/{INSTANCE}"
    response = requests.post(url, json={}, headers=HEADERS, timeout=30)
    response.raise_for_status()
    data = response.json()
    return data if isinstance(data, list) else data.get("chats") or []


def find_messages(remote_jid: str, limit: int = 50) -> list[dict]:
    """
    Nachrichten-Historie eines einzelnen Chats (Evolution v2
    /chat/findMessages) — für app.services.catchup.
    """
    url = f"{BASE_URL}/chat/findMessages/{INSTANCE}"
    payload = {"where": {"key": {"remoteJid": remote_jid}}, "limit": limit}
    response = requests.post(url, json=payload, headers=HEADERS, timeout=30)
    response.raise_for_status()
    data = response.json()
    return (data.get("messages") or {}).get("records") or []


def connection_state() -> str:
    """
    Zustand der WhatsApp-Verbindung: "open", "connecting", "close" — oder
    "missing", wenn es die Instanz in Evolution (noch oder nicht mehr) gibt.
    """
    url = f"{BASE_URL}/instance/connectionState/{INSTANCE}"
    response = requests.get(url, headers=HEADERS, timeout=15)
    if response.status_code == 404:
        return "missing"
    response.raise_for_status()
    return (response.json().get("instance") or {}).get("state") or "unknown"


def get_qr_code() -> str | None:
    """
    Startet (falls nötig) den Verbindungsaufbau und liefert den QR-Code als
    data:-URL — None, solange Evolution noch keinen erzeugt hat.
    """
    url = f"{BASE_URL}/instance/connect/{INSTANCE}"
    response = requests.get(url, headers=HEADERS, timeout=20)
    response.raise_for_status()
    qr = response.json().get("base64")
    return qr if qr and qr.startswith("data:image/") else None


def logout_instance() -> None:
    """Trennt die verbundene WhatsApp-Nummer (für einen Nummernwechsel)."""
    url = f"{BASE_URL}/instance/logout/{INSTANCE}"
    response = requests.delete(url, headers=HEADERS, timeout=20)
    response.raise_for_status()


def create_instance() -> None:
    """Legt die Instanz an (braucht den globalen Evolution-API-Key)."""
    payload = {"instanceName": INSTANCE, "integration": "WHATSAPP-BAILEYS", "qrcode": False}
    response = requests.post(f"{BASE_URL}/instance/create", json=payload, headers=HEADERS, timeout=30)
    response.raise_for_status()


def set_webhook(url: str) -> None:
    """Meldet Evolution, wohin eingehende Nachrichten und Verbindungswechsel gehen."""
    payload = {"webhook": {
        "enabled": True,
        "url": url,
        "headers": {webhook_auth.EVOLUTION_HEADER: webhook_auth.secret("evolution")},
        "byEvents": False,
        "base64": False,
        "events": ["MESSAGES_UPSERT", "CONNECTION_UPDATE"],
    }}
    response = requests.post(f"{BASE_URL}/webhook/set/{INSTANCE}", json=payload, headers=HEADERS, timeout=20)
    response.raise_for_status()
