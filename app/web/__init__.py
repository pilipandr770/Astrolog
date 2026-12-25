"""Website des Dienstes (eigener Prozess, web_app.py): Tarot-Legung mit Kauf und Kundenbereich."""
import hashlib
from datetime import timedelta
from pathlib import Path

from flask import Flask, render_template, request
from werkzeug.middleware.proxy_fix import ProxyFix

from app.config import Config
from app.db import init_db
from app.web import service
from app.web.routes import web

# Nur eigene Dateien: keine fremden Schriften, Skripte oder Zähler
_CSP = (
    "default-src 'self'; img-src 'self' data:; object-src 'none'; base-uri 'none'; "
    "frame-ancestors 'none'; form-action 'self' https://checkout.stripe.com"
)


def create_web_app(start_worker: bool = True) -> Flask:
    if Config.SECRET_KEY in ("", "dev", "change-me") and not Config.WEB_DEV_MODE:
        raise RuntimeError("SECRET_KEY ist nicht gesetzt: die Sitzungen der Website wären fälschbar")

    app = Flask(__name__, template_folder="templates", static_folder="static", static_url_path="/static")
    app.secret_key = Config.SECRET_KEY
    app.config.update(
        SESSION_COOKIE_NAME="astrolog",
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SECURE=not Config.WEB_DEV_MODE,
        SESSION_COOKIE_SAMESITE="Lax",
        PERMANENT_SESSION_LIFETIME=timedelta(days=30),
        MAX_CONTENT_LENGTH=32 * 1024,
    )
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)
    init_db()
    app.register_blueprint(web)

    # Browser und Cloudflare halten Dateien aus /static stundenlang: die Prüfsumme
    # in der Adresse sorgt dafür, dass nach einem Update sofort die neuen geladen werden
    versions = {path.name: hashlib.sha256(path.read_bytes()).hexdigest()[:10]
                for path in Path(app.static_folder).iterdir() if path.is_file()}

    @app.url_defaults
    def versioned(endpoint, values):
        if endpoint == "static" and values.get("filename") in versions:
            values["v"] = versions[values["filename"]]

    @app.errorhandler(404)
    def not_found(_error):
        return render_template("not_found.html"), 404

    @app.after_request
    def security_headers(response):
        response.headers["Content-Security-Policy"] = _CSP
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "same-origin"
        if not request.path.startswith(("/static/", "/cards/", "/fonts/")):
            response.headers["Cache-Control"] = "no-store"
        return response

    if start_worker:
        service.start_worker()
    return app
