import sys
import os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from unittest.mock import patch

import pytest

from app.config import Config
from app.models import settings
from app.services import catchup, evolution_api, telegram_api


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(Config, "DATABASE_PATH", str(tmp_path / "test_admin.db"))
    monkeypatch.setattr(Config, "ADMIN_PASSWORD", "test123")

    # admin_app wird nur beim allerersten Import wirklich ausgeführt (Modul-
    # Caching) — init_db() hier erneut aufrufen, damit jeder Test sein
    # eigenes frisches tmp_path-DB-Schema bekommt (init_db ist idempotent).
    from app.db import init_db
    init_db()

    import admin_app
    admin_app.app.config.update(TESTING=True, SECRET_KEY="test-secret", SESSION_COOKIE_SECURE=False)

    from app.routes import admin
    admin._login_failures.clear()
    # die Übersicht liest sonst die Zahlungen aus Stripe
    monkeypatch.setattr(admin.ledger, "load", lambda refresh=False: ([
        {"when": 1_798_200_000, "channel": "Telegram", "product": "Tarot", "cents": 300, "refunded": 0,
         "customer": "tg:1", "code": "FELIX"}], ""))

    with admin_app.app.test_client() as c:
        yield c


def csrf(client):
    """Token aus der Sitzung des Test-Clients, legt bei Bedarf eines an."""
    with client.session_transaction() as sess:
        sess.setdefault("csrf_token", "test-csrf")
        return sess["csrf_token"]


def post(client, url, data=None, **kwargs):
    return client.post(url, data={**(data or {}), "csrf_token": csrf(client)}, **kwargs)


def login(client):
    post(client, "/admin/login", {"password": "test123"})


def test_dashboard_redirects_when_not_logged_in(client):
    resp = client.get("/admin/", follow_redirects=True)
    assert resp.status_code == 200
    assert "Passwort" in resp.get_data(as_text=True)


def test_login_wrong_password_shows_error(client):
    resp = post(client, "/admin/login", {"password": "wrong"})
    assert "Falsches Passwort" in resp.get_data(as_text=True)


def test_login_correct_password_reaches_dashboard(client):
    resp = post(client, "/admin/login", {"password": "test123"}, follow_redirects=True)
    assert resp.status_code == 200
    body = resp.get_data(as_text=True)
    assert "bersicht" in body  # "Übersicht" (Encoding-unabhängiger Teilstring)
    assert "3.00 €" in body and "Tarot" in body and "FELIX" in body


def test_logout_requires_login_again(client):
    login(client)
    client.get("/admin/logout")
    resp = client.get("/admin/", follow_redirects=True)
    assert "Passwort" in resp.get_data(as_text=True)


def test_instructions_roundtrip(client):
    login(client)
    resp = post(
        client, "/admin/instructions", {"instructions": "Sei besonders freundlich."}, follow_redirects=True
    )
    assert "Sei besonders freundlich." in resp.get_data(as_text=True)

    # Persisted across a fresh GET too
    resp = client.get("/admin/instructions")
    assert "Sei besonders freundlich." in resp.get_data(as_text=True)


def test_post_without_csrf_token_is_rejected(client):
    login(client)
    resp = client.post("/admin/instructions", data={"instructions": "von fremder Seite"})
    assert resp.status_code == 400
    assert "von fremder Seite" not in client.get("/admin/instructions").get_data(as_text=True)


def test_login_is_locked_after_too_many_failures(client):
    for _ in range(5):
        post(client, "/admin/login", {"password": "wrong"})
    resp = post(client, "/admin/login", {"password": "test123"})
    assert resp.status_code == 429


def test_connect_pages_require_login(client):
    for url in ("/admin/connect", "/admin/connect/whatsapp", "/admin/connect/telegram"):
        assert client.get(url).status_code == 302
    assert post(client, "/admin/connect/whatsapp/qr").status_code == 302


def test_whatsapp_page_offers_qr_when_disconnected(client):
    login(client)
    with patch.object(evolution_api, "connection_state", return_value="close"):
        body = client.get("/admin/connect/whatsapp").get_data(as_text=True)
    assert "show-qr" in body
    assert "Nummer trennen" not in body


def test_whatsapp_page_offers_logout_when_connected(client):
    login(client)
    with patch.object(evolution_api, "connection_state", return_value="open"):
        body = client.get("/admin/connect/whatsapp").get_data(as_text=True)
    assert "Nummer trennen" in body
    assert "show-qr" not in body


def test_whatsapp_qr_endpoint_returns_code(client):
    login(client)
    with patch.object(evolution_api, "connection_state", return_value="close"), \
            patch.object(evolution_api, "get_qr_code", return_value="data:image/png;base64,AAA"):
        resp = post(client, "/admin/connect/whatsapp/qr")
    assert resp.get_json() == {"state": "close", "qr": "data:image/png;base64,AAA"}


def test_telegram_page_shows_bot_link_and_webhook(client, monkeypatch):
    monkeypatch.setattr(Config, "TELEGRAM_BOT_TOKEN", "token")
    login(client)
    with patch.object(telegram_api, "get_me", return_value={"username": "TestBot"}), \
            patch.object(telegram_api, "get_webhook_info",
                         return_value={"url": "https://example.test/webhook/telegram"}):
        body = client.get("/admin/connect/telegram").get_data(as_text=True)
    assert "https://t.me/TestBot" in body
    assert "Webhook neu setzen" in body


def test_telegram_webhook_is_set_for_current_https_host(client):
    login(client)
    with patch.object(telegram_api, "set_webhook") as set_webhook:
        post(client, "/admin/connect/telegram/webhook", base_url="http://localhost")
        set_webhook.assert_not_called()
        post(client, "/admin/connect/telegram/webhook",
             headers={"X-Forwarded-Proto": "https"})
    set_webhook.assert_called_once_with("https://localhost/webhook/telegram")


def _setup_whatsapp(client, state):
    login(client)
    with patch.object(evolution_api, "connection_state", return_value=state), \
            patch.object(evolution_api, "create_instance") as create, \
            patch.object(evolution_api, "set_webhook") as set_webhook:
        post(client, "/admin/connect/whatsapp/setup", headers={"X-Forwarded-Proto": "https"})
    set_webhook.assert_called_once_with("https://localhost/webhook/evolution")
    return create


def test_missing_instance_is_created_and_old_history_blocked(client):
    create = _setup_whatsapp(client, "missing")
    create.assert_called_once_with()
    assert int(settings.get_setting(catchup.NOT_BEFORE_KEY, "0")) > 0


def test_existing_instance_only_gets_its_webhook_reset(client):
    create = _setup_whatsapp(client, "close")
    create.assert_not_called()
    assert settings.get_setting(catchup.NOT_BEFORE_KEY, "0") == "0"


def test_whatsapp_page_offers_to_create_missing_instance(client):
    login(client)
    with patch.object(evolution_api, "connection_state", return_value="missing"):
        body = client.get("/admin/connect/whatsapp").get_data(as_text=True)
    assert "Instanz anlegen" in body
    assert "show-qr" not in body
