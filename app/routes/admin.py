"""
Admin-Oberfläche: Login, Zahlungsstatistik, zusätzliche Anweisungen für
Claude und das Verbinden der Kanäle (WhatsApp per QR-Code, Telegram per
Webhook). Läuft als eigener Flask-Prozess auf einem separaten Port (siehe
admin_app.py) und ist über Traefik unter /admin per HTTPS öffentlich
erreichbar — deshalb Passwort, Sperre nach Fehlversuchen und CSRF-Token.

Fehler aus den Telegram-Aufrufen werden bewusst nur mit ihrem Typ geloggt:
die Exception-Texte von requests enthalten die URL und damit den Bot-Token.
"""
import logging
import secrets
import threading
import time
from functools import wraps

from flask import (
    Blueprint, abort, flash, jsonify, redirect, render_template, request, session, url_for,
)

from app.config import Config
from app.models import conversation_state, settings
from app.services import catchup, evolution_api, telegram_api

logger = logging.getLogger(__name__)

admin_bp = Blueprint("admin", __name__, url_prefix="/admin")

INSTRUCTIONS_KEY = "extra_claude_instructions"

TELEGRAM_WEBHOOK_PATH = "/webhook/telegram"
WHATSAPP_WEBHOOK_PATH = "/webhook/evolution"

MAX_LOGIN_FAILURES = 5
LOGIN_LOCK_SECONDS = 15 * 60

# Reicht im Speicher: der Admin-Dienst läuft mit genau einem gunicorn-Worker.
_login_failures: dict[str, list[float]] = {}
_login_lock = threading.Lock()


def _recent_failures(ip: str) -> list[float]:
    cutoff = time.time() - LOGIN_LOCK_SECONDS
    recent = [t for t in _login_failures.get(ip, []) if t > cutoff]
    if recent:
        _login_failures[ip] = recent
    else:
        _login_failures.pop(ip, None)
    return recent


def _csrf_token() -> str:
    if "csrf_token" not in session:
        session["csrf_token"] = secrets.token_urlsafe(32)
    return session["csrf_token"]


@admin_bp.app_context_processor
def _inject_csrf_token():
    return {"csrf_token": _csrf_token}


@admin_bp.before_request
def _check_csrf():
    if request.method != "POST":
        return None
    sent = request.form.get("csrf_token") or request.headers.get("X-CSRF-Token") or ""
    expected = session.get("csrf_token") or ""
    if not expected or not secrets.compare_digest(sent.encode(), expected.encode()):
        abort(400, "Sitzung abgelaufen — bitte die Seite neu laden.")
    return None


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not session.get("is_admin"):
            return redirect(url_for("admin.login"))
        return view(*args, **kwargs)
    return wrapped


@admin_bp.route("/login", methods=["GET", "POST"])
def login():
    error = None
    if request.method == "POST":
        ip = request.remote_addr or "?"
        password = request.form.get("password", "")
        with _login_lock:
            if len(_recent_failures(ip)) >= MAX_LOGIN_FAILURES:
                error = "Zu viele Fehlversuche. Bitte in 15 Minuten erneut versuchen."
                return render_template("admin_login.html", error=error), 429
            ok = bool(Config.ADMIN_PASSWORD) and secrets.compare_digest(
                password.encode(), Config.ADMIN_PASSWORD.encode()
            )
            if ok:
                _login_failures.pop(ip, None)
            else:
                _login_failures.setdefault(ip, []).append(time.time())
        if ok:
            session.clear()
            session.permanent = True
            session["is_admin"] = True
            return redirect(url_for("admin.dashboard"))
        logger.warning("Fehlgeschlagene Admin-Anmeldung von %s", ip)
        error = "Falsches Passwort."
    return render_template("admin_login.html", error=error)


@admin_bp.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("admin.login"))


@admin_bp.route("/")
@login_required
def dashboard():
    stats = conversation_state.get_stats()
    try:
        revenue = stats["paid_count"] * float(Config.REPORT_PRICE_EUR)
    except ValueError:
        revenue = None
    return render_template(
        "admin_dashboard.html",
        stats=stats,
        revenue=revenue,
        report_price=Config.REPORT_PRICE_EUR,
    )


@admin_bp.route("/instructions", methods=["GET", "POST"])
@login_required
def instructions():
    saved = False
    if request.method == "POST":
        settings.set_setting(INSTRUCTIONS_KEY, request.form.get("instructions", "").strip())
        saved = True
    current = settings.get_setting(INSTRUCTIONS_KEY, "")
    return render_template("admin_instructions.html", current=current, saved=saved)


# --- Kanäle verbinden ---


@admin_bp.route("/connect")
@login_required
def connect():
    return render_template("admin_connect.html")


def _whatsapp_state() -> str | None:
    try:
        return evolution_api.connection_state()
    except Exception as exc:
        logger.warning("Evolution-Status nicht abrufbar: %s", type(exc).__name__)
        return None


@admin_bp.route("/connect/whatsapp")
@login_required
def connect_whatsapp():
    return render_template(
        "admin_connect_whatsapp.html",
        state=_whatsapp_state(),
        instance=Config.EVOLUTION_INSTANCE_NAME,
        evolution_manager_url=Config.EVOLUTION_MANAGER_URL,
    )


def _ignore_messages_before_now() -> None:
    settings.set_setting(catchup.NOT_BEFORE_KEY, str(int(time.time())))


@admin_bp.route("/connect/whatsapp/setup", methods=["POST"])
@login_required
def connect_whatsapp_setup():
    """Legt die Instanz an, falls sie fehlt, und setzt (immer) den Webhook."""
    if not request.is_secure:
        flash("Nur über die HTTPS-Adresse der Admin-Seite möglich.", "error")
        return redirect(url_for("admin.connect_whatsapp"))
    state = _whatsapp_state()
    if state is None:
        flash("Evolution API ist nicht erreichbar.", "error")
        return redirect(url_for("admin.connect_whatsapp"))
    try:
        if state == "missing":
            _ignore_messages_before_now()
            evolution_api.create_instance()
        evolution_api.set_webhook(f"https://{request.host}{WHATSAPP_WEBHOOK_PATH}")
        flash("WhatsApp-Instanz ist eingerichtet.", "success")
    except Exception as exc:
        logger.warning("WhatsApp-Einrichtung fehlgeschlagen: %s", type(exc).__name__)
        flash("Einrichtung fehlgeschlagen.", "error")
    return redirect(url_for("admin.connect_whatsapp"))


@admin_bp.route("/connect/whatsapp/qr", methods=["POST"])
@login_required
def connect_whatsapp_qr():
    """Wird von der WhatsApp-Seite alle paar Sekunden abgefragt."""
    state = _whatsapp_state()
    if state is None:
        return jsonify({"state": None, "qr": None}), 502
    if state in ("open", "missing"):
        return jsonify({"state": state, "qr": None})
    try:
        qr = evolution_api.get_qr_code()
    except Exception as exc:
        logger.warning("QR-Code nicht abrufbar: %s", type(exc).__name__)
        return jsonify({"state": state, "qr": None}), 502
    return jsonify({"state": state, "qr": qr})


@admin_bp.route("/connect/whatsapp/logout", methods=["POST"])
@login_required
def connect_whatsapp_logout():
    try:
        evolution_api.logout_instance()
        _ignore_messages_before_now()
        flash("WhatsApp-Nummer getrennt.", "success")
    except Exception as exc:
        logger.warning("WhatsApp-Trennen fehlgeschlagen: %s", type(exc).__name__)
        flash("Trennen fehlgeschlagen.", "error")
    return redirect(url_for("admin.connect_whatsapp"))


@admin_bp.route("/connect/telegram")
@login_required
def connect_telegram():
    bot, webhook = None, None
    if Config.TELEGRAM_BOT_TOKEN:
        try:
            bot = telegram_api.get_me()
            webhook = telegram_api.get_webhook_info()
        except Exception as exc:
            logger.warning("Telegram-Status nicht abrufbar: %s", type(exc).__name__)
    connected = bool(webhook) and (webhook.get("url") or "").endswith(TELEGRAM_WEBHOOK_PATH)
    return render_template(
        "admin_connect_telegram.html",
        has_token=bool(Config.TELEGRAM_BOT_TOKEN),
        bot=bot,
        webhook=webhook,
        connected=connected,
    )


@admin_bp.route("/connect/telegram/webhook", methods=["POST"])
@login_required
def connect_telegram_webhook():
    """
    Registriert den Webhook auf der Domain, über die die Admin-Seite gerade
    aufgerufen wird (Bot und Admin teilen sie sich, siehe docker-compose.yml).
    """
    if not request.is_secure:
        flash("Nur über die HTTPS-Adresse der Admin-Seite möglich.", "error")
        return redirect(url_for("admin.connect_telegram"))
    try:
        telegram_api.set_webhook(f"https://{request.host}{TELEGRAM_WEBHOOK_PATH}")
        flash("Telegram-Webhook gesetzt.", "success")
    except Exception as exc:
        logger.warning("Telegram-Webhook nicht gesetzt: %s", type(exc).__name__)
        flash("Webhook konnte nicht gesetzt werden.", "error")
    return redirect(url_for("admin.connect_telegram"))
