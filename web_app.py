"""
Eigener Prozess für die Website (app/web/). Lokal ansehen:
    WEB_DEV_MODE=true python web_app.py     ->  http://localhost:5020
Im Container läuft gunicorn mit genau einem Worker (Hintergrunddienst für
Zahlungen und PDFs, siehe app/web/service.py).
"""
import logging
import os

from app.web import create_web_app

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

app = create_web_app()

if __name__ == "__main__":
    app.run(host="127.0.0.1", port=int(os.getenv("PORT", "5020")), debug=False)
