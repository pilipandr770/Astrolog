"""E-Mail über SMTP (Login-Link, fertige Legung, Widerrufsbestätigung)."""
import smtplib
import ssl
from email.message import EmailMessage

from app.config import Config


def operator() -> str:
    """Postfach des Anbieters."""
    return Config.OPERATOR_EMAIL or Config.MAIL_FROM


def is_configured() -> bool:
    return bool(Config.SMTP_HOST and Config.MAIL_FROM)


def send(to: str, subject: str, body: str) -> None:
    message = EmailMessage()
    message["From"], message["To"], message["Subject"] = Config.MAIL_FROM, to, subject
    message.set_content(body)
    context = ssl.create_default_context()
    if Config.SMTP_PORT == 465:
        server = smtplib.SMTP_SSL(Config.SMTP_HOST, Config.SMTP_PORT, timeout=30, context=context)
    else:
        server = smtplib.SMTP(Config.SMTP_HOST, Config.SMTP_PORT, timeout=30)
    with server:
        if Config.SMTP_PORT != 465:
            server.starttls(context=context)
        if Config.SMTP_USER:
            server.login(Config.SMTP_USER, Config.SMTP_PASSWORD)
        server.send_message(message)
