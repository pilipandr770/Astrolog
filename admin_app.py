"""
Eigener Flask-Prozess für die Admin-Oberfläche (app/routes/admin.py) — läuft
auf einem separaten Port (Config.ADMIN_PORT), getrennt vom öffentlichen
Bot-Webhook in run.py. Traefik leitet https://<domain>/admin hierher (siehe
docker-compose.yml); zusätzlich hängt der Port an 127.0.0.1 für den Zugriff
per SSH-Tunnel (`ssh -L 5001:localhost:5001 user@vps`).
"""
from datetime import timedelta

from flask import Flask
from werkzeug.middleware.proxy_fix import ProxyFix

from app.config import Config
from app.db import init_db
from app.routes.admin import admin_bp


def create_admin_app():
    # template_folder explizit setzen: admin_app.py liegt im Projekt-Root,
    # Flasks Standardsuche wäre sonst ./templates statt app/templates.
    app = Flask(__name__, template_folder="app/templates")
    app.secret_key = Config.SECRET_KEY
    app.config.update(
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SECURE=True,
        SESSION_COOKIE_SAMESITE="Lax",
        PERMANENT_SESSION_LIFETIME=timedelta(hours=12),
    )
    # Genau ein Proxy (Traefik) davor: echte Client-IP für die Login-Sperre,
    # https-Schema und Host für Weiterleitungen und den Telegram-Webhook.
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)
    init_db()
    app.register_blueprint(admin_bp)

    @app.after_request
    def security_headers(response):
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "same-origin"
        response.headers["Cache-Control"] = "no-store"
        return response

    return app


app = create_admin_app()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=Config.ADMIN_PORT, debug=False)
