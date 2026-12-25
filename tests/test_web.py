import json
import os
import re
import sys
from types import SimpleNamespace

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest

from app.config import Config
from app.services import claude_service, pdf_generator, stripe_service, tarot
from app.web import create_web_app, i18n, mail, service, store

QUESTION = "Worauf sollte ich bei der Arbeit achten?"


@pytest.fixture()
def site(tmp_path, monkeypatch):
    for name, value in {
        "DATABASE_PATH": str(tmp_path / "bot.db"), "SECRET_KEY": "test-secret", "WEB_DEV_MODE": False,
        "WEB_SALES_ENABLED": True, "WEB_BASE_URL": "https://astro.example", "TAROT_PRICE_EUR": "4.99",
        "SMTP_HOST": "smtp.example", "MAIL_FROM": "shop@example.org", "WEB_TEASERS_PER_IP_PER_DAY": 2,
    }.items():
        monkeypatch.setattr(Config, name, value)
    fakes = SimpleNamespace(mails=[], sessions=[], paid=False, open_url=None, broken=False, teasers=0)

    def teaser(birth_data, question, card):
        fakes.teasers += 1
        return f"Kostprobe auf {birth_data['language']}"

    def reading(birth_data, question, spread):
        if fakes.broken:
            raise ValueError("unvollständig")
        return {
            "title": "Titel", "labels": {"reversed": "umgekehrt"},
            "cards": [{"position_name": "P", "position_meaning": "M", "card_name": c["name"],
                       "translation": "T", "for_you": "<script>x</script>"} for c in spread],
            "summary": "Eins.\nZwei.", "key_points": ["A"],
        }

    def pdf(path, *args):
        with open(path, "wb") as f:
            f.write(b"%PDF-1.4")

    def checkout(phone, success_url, **kwargs):
        fakes.sessions.append({"phone": phone, "success_url": success_url, **kwargs})
        return {"id": f"cs_{len(fakes.sessions)}", "url": "https://checkout.stripe.com/pay"}

    monkeypatch.setattr(claude_service, "generate_tarot_teaser", teaser)
    monkeypatch.setattr(claude_service, "generate_tarot_reading", reading)
    monkeypatch.setattr(pdf_generator, "generate_tarot_report_pdf", pdf)
    monkeypatch.setattr(stripe_service, "create_checkout_session", checkout)
    monkeypatch.setattr(stripe_service, "get_payment_status", lambda sid: "paid" if fakes.paid else "unpaid")
    monkeypatch.setattr(stripe_service, "get_session", lambda sid: SimpleNamespace(
        status="open" if fakes.open_url else "expired", url=fakes.open_url))
    monkeypatch.setattr(mail, "send", lambda to, subject, body: fakes.mails.append((to, subject, body)))
    # Im Test läuft die Erstellung sofort statt in einem Thread
    monkeypatch.setattr(service, "start_generation", service.generate)
    service._last_check.clear()
    app = create_web_app(start_worker=False)
    fakes.app = app
    return fakes


def _client(site):
    client = site.app.test_client()
    client.environ_base["wsgi.url_scheme"] = "https"
    return client


def _csrf(client, path="/de/tarot"):
    page = client.get(path, base_url="https://localhost").get_data(as_text=True)
    return re.search(r'name="csrf" value="([^"]+)"', page).group(1)


def _post(client, path, **data):
    data.setdefault("csrf", _csrf(client))
    return client.post(path, data=data, base_url="https://localhost")


def _get(client, path):
    return client.get(path, base_url="https://localhost")


def _drawn(client, lang="de"):
    shuffled = _post(client, f"/{lang}/tarot/shuffle", question=QUESTION)
    reading_id = shuffled.headers["Location"].split("r=")[1]
    assert _post(client, f"/{lang}/tarot/draw", r=reading_id).status_code == 303
    return reading_id


def _buy(client, reading_id, lang="de", email="kunde@example.org"):
    return _post(client, f"/{lang}/reading/{reading_id}/checkout", email=email, terms="1", digital="1")


def test_every_language_has_every_text():
    keys = set(i18n.texts("de"))
    for lang in i18n.LANGUAGES:
        assert set(i18n.texts(lang)) == keys, lang
        for card_id in tarot.card_ids():
            assert i18n.card_name(card_id, lang)
        assert len({i18n.card_name(c, lang) for c in tarot.card_ids()}) == 78, lang
        assert i18n.position_name(10, lang)


def test_pages_in_four_languages_and_security_headers(site):
    client = _client(site)
    for lang in i18n.LANGUAGES:
        for path in ("", "tarot", "cabinet", "impressum", "datenschutz", "agb", "widerruf"):
            response = _get(client, f"/{lang}/{path}")
            assert response.status_code == 200, (lang, path)
            assert "script-src" not in response.headers["Content-Security-Policy"]
            assert "default-src 'self'" in response.headers["Content-Security-Policy"]
    assert client.get("/", headers={"Accept-Language": "uk,de;q=0.5"}).headers["Location"] == "/uk/"
    assert _get(client, "/de/nichts").status_code == 404
    assert _get(client, "/cards/major_00.jpg").status_code == 200
    assert _get(client, "/cards/..%2Fconfig.jpg").status_code == 404


def test_shuffle_needs_csrf_and_question(site):
    client = _client(site)
    assert client.post("/de/tarot/shuffle", data={"question": QUESTION}).status_code == 400
    assert _post(client, "/de/tarot/shuffle", question="kurz").status_code == 422
    assert _post(client, "/de/tarot/shuffle", question="x" * 301).status_code == 422


def test_reshuffle_keeps_one_reading_and_draw_fixes_ten_cards(site):
    client = _client(site)
    first = _post(client, "/de/tarot/shuffle", question=QUESTION).headers["Location"].split("r=")[1]
    deck = store.get_reading(first)["deck"]
    again = _post(client, "/de/tarot/shuffle", question=QUESTION, r=first).headers["Location"].split("r=")[1]
    assert again == first and store.get_reading(first)["deck"] != deck
    _post(client, "/de/tarot/draw", r=first)
    item = store.get_reading(first)
    assert item["status"] == "drawn" and item["deck"] is None
    assert len(json.loads(item["spread"])) == 10
    spread = item["spread"]
    _post(client, "/de/tarot/draw", r=first)
    assert store.get_reading(first)["spread"] == spread


def test_reading_belongs_to_one_browser(site):
    owner, stranger = _client(site), _client(site)
    reading_id = _drawn(owner)
    assert _get(owner, f"/de/reading/{reading_id}").status_code == 200
    for path in ("", "/status", "/pdf"):
        assert _get(stranger, f"/de/reading/{reading_id}{path}").status_code == 404
    assert _buy(stranger, reading_id).status_code == 404


def test_teaser_is_cached_and_limited_per_day(site):
    client = _client(site)
    ids = [_drawn(client) for _ in range(3)]

    def teaser(reading_id):
        return client.post(f"/de/reading/{reading_id}/teaser", headers={"X-CSRF-Token": _csrf(client)},
                           base_url="https://localhost")

    assert teaser(ids[0]).get_json()["text"] == "Kostprobe auf Deutsch"
    assert teaser(ids[0]).status_code == 200 and site.teasers == 1
    assert teaser(ids[1]).status_code == 200
    assert teaser(ids[2]).status_code == 429 and site.teasers == 2


def test_no_sale_while_switched_off_or_without_email(site, monkeypatch):
    client = _client(site)
    reading_id = _drawn(client)
    monkeypatch.setattr(Config, "WEB_SALES_ENABLED", False)
    assert _buy(client, reading_id).status_code == 404
    monkeypatch.setattr(Config, "WEB_SALES_ENABLED", True)
    monkeypatch.setattr(Config, "SMTP_HOST", "")
    assert _buy(client, reading_id).status_code == 404
    assert not site.sessions


def test_consent_and_email_are_required(site):
    client = _client(site)
    reading_id = _drawn(client)
    response = _post(client, f"/de/reading/{reading_id}/checkout", email="kunde@example.org", terms="1")
    assert "error=error_consent" in response.headers["Location"]
    assert "error=error_email" in _buy(client, reading_id, email="keine").headers["Location"]
    assert not site.sessions


def test_purchase_report_pdf_and_mail(site):
    client = _client(site)
    reading_id = _drawn(client, "ru")
    response = _buy(client, reading_id, "ru")
    assert response.headers["Location"] == "https://checkout.stripe.com/pay"
    session = site.sessions[0]
    assert session["phone"] == f"web:{reading_id}" and session["price_eur"] == "4.99"
    assert session["success_url"] == f"https://astro.example/ru/reading/{reading_id}"
    assert store.get_reading(reading_id)["consent_at"]

    # nicht bezahlt: kein Bericht
    assert _get(client, f"/ru/reading/{reading_id}/status").get_json()["status"] == "awaiting_payment"
    assert _get(client, f"/ru/reading/{reading_id}/pdf").status_code == 404

    site.paid = True
    service._last_check.clear()
    assert _get(client, f"/ru/reading/{reading_id}/status").get_json()["status"] == "ready"
    # Namen von Position und Karte bestimmt der Code, nicht das Modell
    cards = json.loads(store.get_reading(reading_id)["interpretation"])["cards"]
    assert cards[0]["position_name"] == i18n.position_name(1, "ru")
    assert cards[6]["position_name"] == "Вы сами"
    first = service.spread_of(store.get_reading(reading_id))[0]
    assert cards[0]["card_name"] == i18n.card_name(first["card_id"], "ru")
    page = _get(client, f"/ru/reading/{reading_id}").get_data(as_text=True)
    assert "&lt;script&gt;" in page and "<script>x</script>" not in page
    assert _get(client, f"/ru/reading/{reading_id}/pdf").data.startswith(b"%PDF")
    (to, _subject, body), = site.mails
    assert to == "kunde@example.org" and "https://astro.example/ru/login/" in body


def test_open_payment_page_is_reused(site):
    client = _client(site)
    reading_id = _drawn(client)
    _buy(client, reading_id)
    site.open_url = "https://checkout.stripe.com/old"
    assert _buy(client, reading_id).headers["Location"] == "https://checkout.stripe.com/old"
    assert len(site.sessions) == 1


def test_background_run_delivers_after_closed_tab_and_retries(site):
    client = _client(site)
    reading_id = _drawn(client)
    _buy(client, reading_id)
    site.paid, site.broken = True, True
    service.run_once()
    assert store.get_reading(reading_id)["status"] == "failed"
    site.broken = False
    service.run_once()
    assert store.get_reading(reading_id)["status"] == "ready"


def test_login_link_works_once_and_typing_an_email_does_not_sign_in(site):
    buyer = _client(site)
    reading_id = _drawn(buyer)
    _buy(buyer, reading_id)
    site.paid = True
    service.run_once()

    # fremder Browser: Adresse kennen reicht nicht
    other = _client(site)
    _post(other, "/de/cabinet", email="kunde@example.org")
    assert _get(other, f"/de/reading/{reading_id}").status_code == 404

    body = site.mails[-1][2]
    path = re.search(r"https://astro\.example(/de/login/\S+)", body).group(1)
    assert _get(other, path).status_code == 200                      # nur ansehen verbraucht nichts
    assert _post(other, path).headers["Location"] == "/de/cabinet"
    assert _get(other, f"/de/reading/{reading_id}").status_code == 200
    third = _client(site)
    assert _post(third, path).status_code == 200
    assert _get(third, f"/de/reading/{reading_id}").status_code == 404


def test_unknown_address_gets_the_same_answer_and_no_mail(site):
    page = _post(_client(site), "/de/cabinet", email="fremd@example.org").get_data(as_text=True)
    assert i18n.t("de", "link_sent") in page and not site.mails


def test_export_and_account_deletion(site):
    client = _client(site)
    reading_id = _drawn(client)
    _buy(client, reading_id)
    site.paid = True
    service.run_once()
    _post(client, "/de/cabinet", email="kunde@example.org")
    path = re.search(r"https://astro\.example(/de/login/\S+)", site.mails[-1][2]).group(1)
    _post(client, path)

    data = _get(client, "/de/export").get_json()
    assert data["email"] == "kunde@example.org" and data["readings"][0]["question"] == QUESTION
    assert os.path.exists(service.pdf_path(reading_id))
    _post(client, "/de/delete", confirm="1")
    assert store.get_reading(reading_id) is None and store.find_user("kunde@example.org") is None
    assert not os.path.exists(service.pdf_path(reading_id))


def test_withdrawal_is_stored_and_confirmed(site):
    response = _post(_client(site), "/de/widerruf", name="Alex Muster", email="kunde@example.org", reference="1")
    assert i18n.t("de", "withdraw_done") in response.get_data(as_text=True)
    assert [m[0] for m in site.mails] == ["kunde@example.org", "shop@example.org"]


def test_unpaid_readings_are_deleted_after_a_week(site):
    client = _client(site)
    reading_id = _drawn(client)
    store._execute("UPDATE web_readings SET created_at = created_at - ?", (8 * 24 * 3600,))
    service.run_once()
    assert store.get_reading(reading_id) is None


def test_site_refuses_to_start_with_default_secret(monkeypatch):
    monkeypatch.setattr(Config, "SECRET_KEY", "change-me")
    monkeypatch.setattr(Config, "WEB_DEV_MODE", False)
    with pytest.raises(RuntimeError):
        create_web_app(start_worker=False)


def test_payment_found_even_after_a_long_outage(site):
    client = _client(site)
    reading_id = _drawn(client)
    _buy(client, reading_id)
    store._execute("UPDATE web_readings SET updated_at = updated_at - ?", (48 * 3600,))
    site.paid = True
    service.run_once()
    assert store.get_reading(reading_id)["status"] == "ready"


def test_operator_hears_about_a_paid_reading_that_keeps_failing(site):
    client = _client(site)
    reading_id = _drawn(client)
    _buy(client, reading_id)
    site.paid, site.broken = True, True
    for _ in range(5):
        service.run_once()
    assert store.get_reading(reading_id)["attempts"] == service.MAX_ATTEMPTS
    assert [m[0] for m in site.mails] == ["shop@example.org"]


def test_impressum_shows_the_operator_without_draft_banner(site, monkeypatch):
    monkeypatch.setattr(Config, "WEB_SALES_ENABLED", False)
    monkeypatch.setattr(Config, "LEGAL_OPERATOR", "Muster GmbH\nMusterweg 1")
    monkeypatch.setattr(Config, "LEGAL_TAX_NOTE", "USt-IdNr.: DE000")
    client = _client(site)
    page = _get(client, "/de/impressum").get_data(as_text=True)
    assert "Musterweg 1" in page and "DE000" in page and i18n.t("de", "legal_draft") not in page
    assert i18n.t("de", "legal_draft") in _get(client, "/de/agb").get_data(as_text=True)
    assert "Musterweg 1" in _get(client, "/de/datenschutz").get_data(as_text=True)


def test_withdrawal_promises_no_mail_without_a_mail_server(site, monkeypatch):
    monkeypatch.setattr(Config, "SMTP_HOST", "")
    response = _post(_client(site), "/de/widerruf", name="Alex Muster", email="kunde@example.org")
    assert i18n.t("de", "withdraw_stored") in response.get_data(as_text=True)
    assert i18n.t("de", "withdraw_done") not in response.get_data(as_text=True)


def test_visitor_address_behind_cloudflare(site):
    from app.web import routes

    def ip(peer, claimed):
        with site.app.test_request_context(environ_base={"REMOTE_ADDR": peer},
                                           headers={"CF-Connecting-IP": claimed}):
            return routes._client_ip()

    assert ip("104.16.1.1", "203.0.113.7") == "203.0.113.7"
    # direkt am Server vorbei an Cloudflare: der Kopf wird ignoriert
    assert ip("198.51.100.9", "203.0.113.7") == "198.51.100.9"
