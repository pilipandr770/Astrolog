"""
Приём входящих сообщений от Telegram Bot API — второй, дублирующий канал
вдобавок к WhatsApp (см. app/routes/webhook.py). Использует ту же
диалоговую логику через app.services.dialog_manager; идентификатор
контакта — "tg:<chat_id>" (см. app/services/messaging.py), полностью
независим от WhatsApp-номеров.
"""
import logging

from flask import Blueprint, request, jsonify
from app import webhook_auth
from app.services import telegram_api, dialog_manager

logger = logging.getLogger(__name__)

telegram_webhook_bp = Blueprint("telegram_webhook", __name__)


@telegram_webhook_bp.route("/webhook/telegram", methods=["POST"])
def telegram_webhook():
    if not webhook_auth.is_valid("telegram", request.headers.get(webhook_auth.TELEGRAM_HEADER)):
        logger.warning("Telegram-Webhook ohne gültiges Geheimnis abgewiesen (%s)", request.remote_addr)
        return jsonify({"status": "forbidden"}), 403

    payload = request.get_json(silent=True) or {}

    message = telegram_api.extract_incoming_message(payload)
    if message is None:
        return jsonify({"status": "ignored"}), 200

    if message["type"] == "button":
        try:
            telegram_api.answer_callback(message["callback_id"])
        except Exception as exc:
            # Nur der Typ: die Fehlermeldung enthält die URL mit dem Bot-Token.
            logger.warning("answerCallbackQuery fehlgeschlagen: %s", type(exc).__name__)

    dialog_manager.handle_message(message["phone"], message)

    return jsonify({"status": "ok"}), 200
