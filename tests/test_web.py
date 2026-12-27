import json
import os
import re
import sqlite3
import sys
from types import SimpleNamespace

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest

from app.config import Config
from app.db import init_db
from app.services import claude_service, geocoding, pdf_generator, stripe_service, tarot
from app.web import consult, create_web_app, horoscope, i18n, mail, service, store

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
            "title": "Titel", "labels": {key: f"L-{key}" for key in claude_service._LABELS},
            "overview": {"strengths": "Stark.", "attention": "Achtsam.", "try": "Probier es."},
            "cards": [{"position_name": "P", "position_meaning": "M", "card_name": c["name"], "front": "Warm.",
                       "translation": "T", "for_you": "<script>x</script>"} for c in spread],
            "summary": "Eins.\nZwei.",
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
        for path in ("", "tarot", "lalkitab", "jyotish", "numerology", "cabinet", "impressum", "datenschutz", "agb", "widerruf"):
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


def test_chosen_result_language_beats_the_page_language_and_survives_visits(site):
    client = _client(site)
    first = _post(client, "/de/tarot/shuffle", question=QUESTION, result_lang="uk").headers["Location"].split("r=")[1]
    assert store.get_reading(first)["lang"] == "uk"
    _post(client, "/de/tarot/draw", r=first, result_lang="uk")
    _get(client, f"/ru/reading/{first}")  # Seite in anderer Sprache öffnen darf die Wahl nicht überschreiben
    item = store.get_reading(first)
    assert item["lang"] == "uk" and item["result_lang"] == "uk"
    # ohne Wahl (oder gleich der Seite) folgt das Ergebnis der Seitensprache wie bisher
    plain = _post(client, "/de/tarot/shuffle", question=QUESTION, result_lang="de").headers["Location"].split("r=")[1]
    assert store.get_reading(plain)["lang"] == "de" and store.get_reading(plain)["result_lang"] is None
    assert _post(client, "/de/tarot/shuffle", question=QUESTION, result_lang="xx").status_code == 303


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
    # vorn warm nach Kapiteln, das Buch im Anhang
    assert page.index("L-strengths") < page.index("L-outcome") < page.index(i18n.t("ru", "appendix_title"))
    context = consult.context(store.get_reading(reading_id))
    assert "Warm." in context and "Stark." in context and "Zitat (Waite)" in context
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


# --- Horoskop -------------------------------------------------------------------

BIRTH = {"birth_date": "1985-03-12", "birth_time": "14:30", "birth_place": "Frankfurt am Main, Deutschland"}
FRANKFURT = {"lat": 50.11, "lon": 8.68, "tz_name": "Europe/Berlin",
             "display_name": "Frankfurt am Main, Hessen, Deutschland"}


@pytest.fixture()
def horo(site, monkeypatch):
    """Karte, Kalender und PDF rechnen echt; Ortssuche und Sprachmodell sind Attrappen."""
    site.places, site.prompts = [], []

    def geocode(place):
        site.places.append(place)
        if place == "Nirgendwo":
            raise ValueError("unbekannt")
        return dict(FRANKFURT)

    def teaser(birth_data, houses, findings, on_website=False):
        site.prompts.append((birth_data, on_website))
        return f"Erster Blick auf {birth_data['language']}"

    def interpretation(birth_data, houses, findings, **kwargs):
        if site.broken:
            return "  "
        site.prompts.append((birth_data, kwargs))
        return "# Deine Karte\n\n## Positionen\n\n| Planet | Haus |\n|---|---|\n| Mond | 4 |\n\n<script>x</script>"

    monkeypatch.setattr(geocoding, "geocode_place", geocode)
    monkeypatch.setattr(horoscope, "GEOCODE_PAUSE_SECONDS", 0)
    monkeypatch.setattr(claude_service, "generate_teaser", teaser)
    monkeypatch.setattr(claude_service, "generate_interpretation", interpretation)
    monkeypatch.setattr(Config, "REPORT_PRICE_EUR", "9.99")
    return site


def _horoscope(client, lang="de", **changes):
    return _post(client, f"/{lang}/lalkitab", **{**BIRTH, **changes})


def _horoscope_id(response):
    assert response.status_code == 303, response.get_data(as_text=True)
    return response.headers["Location"].rsplit("/", 1)[1]


def test_horoscope_in_another_language_than_the_page(horo):
    client = _client(horo)
    reading_id = _horoscope_id(_horoscope(client, lang="de", result_lang="en"))
    assert store.get_reading(reading_id)["lang"] == "en"
    assert _post(client, f"/de/reading/{reading_id}/teaser").get_json()["text"] == "Erster Blick auf Englisch"
    page = _get(client, f"/de/lalkitab?r={reading_id}").get_data(as_text=True)
    assert '<option value="en" lang="en" selected>' in page


def test_birth_form_shows_chart_and_positions_without_the_model(horo):
    client = _client(horo)
    for lang in i18n.LANGUAGES:
        assert _get(client, f"/{lang}/lalkitab").status_code == 200
    reading_id = _horoscope_id(_horoscope(client))
    page = _get(client, f"/de/reading/{reading_id}").get_data(as_text=True)
    assert "<svg" in page and "12.03.1985, 14:30, Frankfurt am Main, Hessen, Deutschland" in page
    assert page.count('class="glyph"') == 9
    assert "Häuser können abweichen" not in page
    assert horo.prompts == []
    assert _get(_client(horo), f"/de/reading/{reading_id}").status_code == 404


def test_unknown_time_is_said_openly(horo):
    client = _client(horo)
    reading_id = _horoscope_id(_horoscope(client, birth_time="", time_unknown="1"))
    assert "Häuser können abweichen" in _get(client, f"/de/reading/{reading_id}").get_data(as_text=True)


@pytest.mark.parametrize("changes, message", [
    ({"birth_date": "1850-01-01"}, "error_birth_date"),
    ({"birth_date": "gestern"}, "error_birth_date"),
    ({"birth_time": ""}, "error_birth_time"),
    ({"birth_place": "x"}, "error_place"),
    ({"birth_place": "Nirgendwo"}, "error_place_unknown"),
])
def test_wrong_birth_data_is_explained_and_kept_in_the_form(horo, changes, message):
    response = _horoscope(_client(horo), **changes)
    page = response.get_data(as_text=True)
    assert response.status_code == 422 and i18n.t("de", message) in page
    assert f'value="{changes.get("birth_place", BIRTH["birth_place"])}"' in page
    assert horo.places == (["Nirgendwo"] if message == "error_place_unknown" else [])


def test_birth_form_needs_csrf_and_has_a_daily_limit(horo):
    client = _client(horo)
    assert _horoscope(client, csrf="falsch").status_code == 400
    for _ in range(20):
        _horoscope_id(_horoscope(client))
    assert _horoscope(client).status_code == 429
    assert len(horo.places) == 20


def test_changing_the_data_keeps_one_horoscope(horo):
    client = _client(horo)
    reading_id = _horoscope_id(_horoscope(client))
    store.update_reading(reading_id, teaser="alt")
    assert f'value="{BIRTH["birth_place"]}"' in _get(client, f"/de/lalkitab?r={reading_id}").get_data(as_text=True)
    assert _horoscope_id(_horoscope(client, r=reading_id, birth_date="1990-01-01")) == reading_id
    assert store.get_reading(reading_id)["teaser"] is None
    # fremde Angaben werden weder angezeigt noch überschrieben
    stranger = _client(horo)
    assert f'value="{BIRTH["birth_place"]}"' not in _get(stranger, f"/de/lalkitab?r={reading_id}").get_data(as_text=True)
    assert _horoscope_id(_horoscope(stranger, r=reading_id)) != reading_id
    assert "1990" in store.get_reading(reading_id)["data"]


def test_horoscope_teaser_uses_the_page_language_and_no_coordinates(horo):
    client = _client(horo)
    reading_id = _horoscope_id(_horoscope(client, lang="ru"))
    response = _post(client, f"/ru/reading/{reading_id}/teaser")
    assert response.get_json()["text"] == "Erster Blick auf Russisch"
    birth_data, on_website = horo.prompts[0]
    assert on_website and birth_data["birth_place"] == "Frankfurt am Main, Deutschland"
    assert not {"birth_lat", "birth_lon", "typed_place"} & set(birth_data)


def test_horoscope_purchase_report_pdf_cabinet_and_export(horo):
    client = _client(horo)
    reading_id = _horoscope_id(_horoscope(client))
    assert "9,99" in _get(client, f"/de/reading/{reading_id}").get_data(as_text=True)
    assert _buy(client, reading_id).status_code == 303
    assert horo.sessions[0]["price_eur"] == "9.99"
    assert "Lal Kitab" in horo.sessions[0]["product_name"]
    horo.paid = True
    service._last_check.clear()
    assert _get(client, f"/de/reading/{reading_id}/status").get_json()["status"] == "ready"
    page = _get(client, f"/de/reading/{reading_id}").get_data(as_text=True)
    assert "<h1>Deine Karte</h1>" in page and "<td>Mond</td>" in page
    assert "<script>x" not in page
    assert horo.prompts[-1][1]["calendar_highlights"]
    pdf_file = _get(client, f"/de/reading/{reading_id}/pdf")
    assert pdf_file.data.startswith(b"%PDF") and "horoscope.pdf" in pdf_file.headers["Content-Disposition"]
    assert horo.mails[-1][1] == "Dein Bericht ist fertig"
    cabinet = _get(client, "/de/cabinet").get_data(as_text=True)
    assert "Horoskop nach dem System Lal Kitab · 12.03.1985" in cabinet

    other = _client(horo)
    token = store.create_login_token("kunde@example.org")
    _post(other, f"/de/login/{token}", csrf=_csrf(other))
    entry = _get(other, "/de/export").get_json()["readings"][0]
    assert entry["service"] == "lalkitab" and entry["birth"]["birth_date"] == "1985-03-12"


def test_empty_model_answer_counts_as_failure(horo):
    client = _client(horo)
    reading_id = _horoscope_id(_horoscope(client))
    _buy(client, reading_id)
    horo.paid = horo.broken = True
    service._last_check.clear()
    assert _get(client, f"/de/reading/{reading_id}/status").get_json()["status"] == "failed"


def test_old_database_gets_the_new_columns(tmp_path, monkeypatch):
    path = str(tmp_path / "alt.db")
    monkeypatch.setattr(Config, "DATABASE_PATH", path)
    conn = sqlite3.connect(path)
    conn.execute(
        "CREATE TABLE web_readings (id TEXT PRIMARY KEY, user_id INTEGER, lang TEXT NOT NULL, question TEXT NOT NULL,"
        " status TEXT NOT NULL DEFAULT 'shuffled', deck TEXT, spread TEXT, teaser TEXT, interpretation TEXT,"
        " stripe_session_id TEXT, consent_at INTEGER, price_cents INTEGER, attempts INTEGER NOT NULL DEFAULT 0,"
        " created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL)")
    conn.execute("INSERT INTO web_readings (id, lang, question, created_at, updated_at) VALUES ('a', 'de', 'q', 1, 1)")
    conn.commit()
    conn.close()
    init_db()
    assert store.get_reading("a")["service"] == "tarot"


# --- Jyotish ----------------------------------------------------------------

@pytest.fixture()
def jyotish_site(horo, monkeypatch):
    def teaser(birth_data, blocks):
        horo.prompts.append((birth_data, blocks))
        return f"Erster Blick ins Buch auf {birth_data['language']}"

    def report(birth_data, blocks):
        if horo.broken:
            raise ValueError("unvollständig")
        horo.prompts.append((birth_data, blocks))
        return {
            "title": "Zwei Bücher, eine Karte",
            "overview": {"strengths": "Stark.", "attention": "Achtsam.", "try": "Probier es."},
            "themes": [{"id": "work", "text": "<script>x</script>", "sources": ["Sun"]}],
            "now": "Jetzt.",
            "texts": {b["id"]: {"translation": f"Übersetzt {b['id']}", "for_you": "<script>x</script>"} for b in blocks},
        }

    def pdf(path, *args):
        with open(path, "wb") as f:
            f.write(b"%PDF-1.4")

    monkeypatch.setattr(claude_service, "generate_jyotish_book_teaser", teaser)
    monkeypatch.setattr(claude_service, "generate_jyotish_book_report", report)
    monkeypatch.setattr(pdf_generator, "generate_jyotish_book_pdf", pdf)
    return horo


def _jyotish(client, lang="de", **changes):
    return _post(client, f"/{lang}/jyotish", **{**BIRTH, **changes})


def test_jyotish_needs_the_birth_time(jyotish_site):
    client = _client(jyotish_site)
    for lang in i18n.LANGUAGES:
        assert 'name="time_unknown"' not in _get(client, f"/{lang}/jyotish").get_data(as_text=True)
    response = _jyotish(client, birth_time="", time_unknown="1")
    assert response.status_code == 422
    assert i18n.t("de", "error_time_needed") in response.get_data(as_text=True)


@pytest.mark.parametrize("lang", i18n.LANGUAGES)
def test_jyotish_free_page_shows_chart_period_and_book_quote(jyotish_site, lang):
    client = _client(jyotish_site)
    reading_id = _horoscope_id(_jyotish(client, lang=lang))
    response = _get(client, f"/{lang}/reading/{reading_id}")
    page = response.get_data(as_text=True)
    assert response.status_code == 200
    assert i18n.t(lang, "current_period_title") in page and "Jataka Chandrika" in page
    assert "<svg" in page and i18n.t(lang, "jyotish_buy_text")[:40] in page
    # Die Häuserzitate gibt es erst im bezahlten Bericht
    assert "ch. XX" not in page and "Kap. XX" not in page and "гл. XX" not in page
    assert not jyotish_site.prompts


def test_jyotish_teaser_sends_no_birth_data(jyotish_site):
    client = _client(jyotish_site)
    reading_id = _horoscope_id(_jyotish(client, lang="ru"))
    response = _post(client, f"/ru/reading/{reading_id}/teaser")
    assert response.get_json()["text"] == "Erster Blick ins Buch auf Russisch"
    birth_data, blocks = jyotish_site.prompts[0]
    assert birth_data == {"language": "Russisch"}
    assert [b["id"] for b in blocks] == ["lagna", "maha", "antar"]
    # Das Modell erfährt, aus welchem Buch jede Stelle stammt
    assert all(q["source"].startswith("Jataka Chandrika") and q["text"] for q in blocks[0]["quotes"])
    sent = json.dumps(blocks, ensure_ascii=False)
    assert "Frankfurt" not in sent and "12.03.1985" not in sent and "14:30" not in sent


def test_jyotish_purchase_report_pdf_cabinet_and_export(jyotish_site):
    client = _client(jyotish_site)
    reading_id = _horoscope_id(_jyotish(client))
    assert _buy(client, reading_id).status_code == 303
    assert jyotish_site.sessions[0]["price_eur"] == "9.99"
    assert "Jyotish" in jyotish_site.sessions[0]["product_name"]
    jyotish_site.paid = True
    service._last_check.clear()
    assert _get(client, f"/de/reading/{reading_id}/status").get_json()["status"] == "ready"

    page = _get(client, f"/de/reading/{reading_id}").get_data(as_text=True)
    assert "Zwei Bücher, eine Karte" in page and "Übersetzt Moon" in page
    # Vorn nach Lebensbereichen, mit Fundstelle in Kartenworten
    assert i18n.t("de", "theme_work") in page and i18n.t("de", "overview_strengths") in page
    assert f"{i18n.t('de', 'theme_source')}: {i18n.planet_name('Sun', 'de')}" in page
    # Zitate und Fundstellen kommen aus den Büchern, nicht vom Modell
    assert "Brihat Jataka, Kap. XX" in page and "Jataka Chandrika, Vers" in page and "occupy" in page
    assert "<script>x" not in page
    pdf_file = _get(client, f"/de/reading/{reading_id}/pdf")
    assert pdf_file.data.startswith(b"%PDF") and "jyotish.pdf" in pdf_file.headers["Content-Disposition"]
    cabinet = _get(client, "/de/cabinet").get_data(as_text=True)
    assert f"{i18n.t('de', 'service_jyotish')} · 12.03.1985" in cabinet
    assert _get(client, f"/en/reading/{reading_id}").status_code == 200

    other = _client(jyotish_site)
    token = store.create_login_token("kunde@example.org")
    _post(other, f"/de/login/{token}", csrf=_csrf(other))
    entry = _get(other, "/de/export").get_json()["readings"][0]
    assert entry["service"] == "jyotish" and entry["birth"]["birth_date"] == "1985-03-12"


def test_jyotish_incomplete_answer_counts_as_failure(jyotish_site):
    client = _client(jyotish_site)
    reading_id = _horoscope_id(_jyotish(client))
    _buy(client, reading_id)
    jyotish_site.paid = jyotish_site.broken = True
    service._last_check.clear()
    assert _get(client, f"/de/reading/{reading_id}/status").get_json()["status"] == "failed"
    assert _get(client, f"/de/reading/{reading_id}").status_code == 200


# --- Zahlen ---------------------------------------------------------------------

# Beispiel des Buchs: die Wörter ergeben 18 und 25, der ganze Name 16
PERSON = {"name": "Lloyd George", "birth_date": "1990-01-02"}


@pytest.fixture()
def numbers_site(site, monkeypatch):
    site.prompts = []

    def teaser(birth_data, block):
        site.prompts.append((birth_data, [block]))
        return f"Erster Blick ins Buch auf {birth_data['language']}"

    def report(birth_data, blocks):
        if site.broken:
            raise ValueError("unvollständig")
        site.prompts.append((birth_data, blocks))
        return {
            "title": "Ein Name, ein Buch",
            "overview": {"strengths": "Stark.", "attention": "Achtsam.", "try": "Probier es."},
            "themes": [{"id": "work", "text": "Beruflich warm.", "sources": ["birth"]}],
            "lucky": "Montag und Grün.",
            "texts": {b["id"]: {"translation": f"Übersetzt {b['id']}", "for_you": "<script>x</script>"} for b in blocks},
        }

    def pdf(path, *args):
        with open(path, "wb") as f:
            f.write(b"%PDF-1.4")

    monkeypatch.setattr(claude_service, "generate_numerology_teaser", teaser)
    monkeypatch.setattr(claude_service, "generate_numerology_report", report)
    monkeypatch.setattr(pdf_generator, "generate_numerology_pdf", pdf)
    monkeypatch.setattr(Config, "REPORT_PRICE_EUR", "9.99")
    monkeypatch.setattr(Config, "NUMEROLOGY_PRICE_EUR", "")
    return site


def _numbers(client, lang="de", **changes):
    return _post(client, f"/{lang}/numerology", **{**PERSON, **changes})


@pytest.mark.parametrize("changes, message", [
    ({"name": "Анна"}, "error_name"),
    ({"name": ""}, "error_name"),
    ({"birth_date": "1850-01-01"}, "error_birth_date"),
    ({"birth_date": "gestern"}, "error_birth_date"),
])
def test_wrong_name_or_date_is_explained_and_kept_in_the_form(numbers_site, changes, message):
    response = _numbers(_client(numbers_site), **changes)
    page = response.get_data(as_text=True)
    assert response.status_code == 422 and i18n.t("de", message) in page
    assert f'value="{changes.get("name", PERSON["name"])}"' in page


@pytest.mark.parametrize("lang", i18n.LANGUAGES)
def test_free_page_shows_the_calculation_and_only_the_birth_number(numbers_site, lang):
    client = _client(numbers_site)
    reading_id = _horoscope_id(_numbers(client, lang=lang))
    response = _get(client, f"/{lang}/reading/{reading_id}")
    page = response.get_data(as_text=True)
    assert response.status_code == 200
    assert "Lloyd George, 02.01.1990" in page and "9 + 7 = 16, 1 + 6 = 7" in page
    assert page.count("<small>") == 11                      # ein Wert je Buchstabe
    assert "The number 2 stands in symbolism" in page
    assert i18n.t(lang, "num_buy_text")[:40] in page
    # Texte zu Name, zusammengesetzten Zahlen und Glück gibt es erst im bezahlten Bericht
    assert "love change and travel" not in page and "Venus" not in page and "muddle" not in page
    assert "materialism striving" not in page and "shades of green" not in page
    assert not numbers_site.prompts
    assert _get(_client(numbers_site), f"/{lang}/reading/{reading_id}").status_code == 404


def test_numbers_teaser_sends_neither_name_nor_date(numbers_site):
    client = _client(numbers_site)
    reading_id = _horoscope_id(_numbers(client, lang="ru"))
    response = _post(client, f"/ru/reading/{reading_id}/teaser")
    assert response.get_json()["text"] == "Erster Blick ins Buch auf Russisch"
    birth_data, blocks = numbers_site.prompts[0]
    assert birth_data == {"language": "Russisch"}
    assert [b["id"] for b in blocks] == ["birth"] and len(blocks[0]["quotes"]) == 2


def test_numbers_purchase_report_pdf_cabinet_and_export(numbers_site):
    client = _client(numbers_site)
    reading_id = _horoscope_id(_numbers(client))
    assert _buy(client, reading_id).status_code == 303
    assert numbers_site.sessions[0]["price_eur"] == "9.99"
    assert "Numbers" in numbers_site.sessions[0]["product_name"]
    numbers_site.paid = True
    service._last_check.clear()
    assert _get(client, f"/de/reading/{reading_id}/status").get_json()["status"] == "ready"

    sent = json.dumps(numbers_site.prompts, ensure_ascii=False)
    for private in ("Lloyd", "George", "LLOYD", "1990", "02.01"):
        assert private not in sent, private

    page = _get(client, f"/de/reading/{reading_id}").get_data(as_text=True)
    assert "Ein Name, ein Buch" in page and "Übersetzt compound_18" in page
    assert page.index("Beruflich warm.") < page.index("Montag und Grün.") < page.index("Übersetzt compound_18")
    assert f"{i18n.t('de', 'theme_source')}: {i18n.t('de', 'num_birth_heading').format(number=2)}" in page
    context = consult.context(store.get_reading(reading_id))
    assert "Beruflich warm." in context and "Montag und Grün." in context and "Lloyd" not in context
    # Zitate und Fundstellen kommen aus dem Buch, nicht vom Modell
    assert "Cheiro&#39;s Book of Numbers, S. 81–82" in page and "materialism striving" in page
    assert "drops of blood" not in page and "[…]" in page
    assert "<script>x" not in page
    pdf_file = _get(client, f"/de/reading/{reading_id}/pdf")
    assert pdf_file.data.startswith(b"%PDF") and "numbers.pdf" in pdf_file.headers["Content-Disposition"]
    cabinet = _get(client, "/de/cabinet").get_data(as_text=True)
    assert f"{i18n.t('de', 'service_numerology')} · 02.01.1990" in cabinet
    assert _get(client, f"/en/reading/{reading_id}").status_code == 200

    other = _client(numbers_site)
    token = store.create_login_token("kunde@example.org")
    _post(other, f"/de/login/{token}", csrf=_csrf(other))
    entry = _get(other, "/de/export").get_json()["readings"][0]
    assert entry["service"] == "numerology" and entry["birth"] == PERSON


def test_changing_the_name_keeps_one_reading(numbers_site):
    client = _client(numbers_site)
    reading_id = _horoscope_id(_numbers(client))
    store.update_reading(reading_id, teaser="alt")
    assert 'value="Lloyd George"' in _get(client, f"/de/numerology?r={reading_id}").get_data(as_text=True)
    assert _horoscope_id(_numbers(client, r=reading_id, name="Jane Smith")) == reading_id
    assert store.get_reading(reading_id)["teaser"] is None
    stranger = _client(numbers_site)
    assert "Jane" not in _get(stranger, f"/de/numerology?r={reading_id}").get_data(as_text=True)
    assert _horoscope_id(_numbers(stranger, r=reading_id)) != reading_id


def test_home_shows_all_four_services(site):
    page = _client(site).get("/ru/").get_data(as_text=True)
    for slide in ("tarot", "jyotish", "lalkitab", "numerology"):
        assert f'id="slide-{slide}"' in page and f'href="#slide-{slide}"' in page
    assert page.count("<h1") == 1
    assert "3 + 5 + 5 + 1 + 2 + 7 = 23" in page
    # die Seite erlaubt keine eingebetteten Stile (Content-Security-Policy)
    assert "style=" not in page
    # Stil und Skript mit Prüfsumme, damit Zwischenspeicher nichts Altes liefern
    assert re.search(r"/static/site\.css\?v=[0-9a-f]{10}", page)
    assert re.search(r"/static/table\.js\?v=[0-9a-f]{10}", page)


def test_dasha_ring_covers_120_years():
    from app.web import showcase

    ring = showcase.dasha_ring()
    assert len(ring) == 9 and sum(part["years"] for part in ring) == 120
    assert [part["start"] for part in ring][:3] == [0, 7, 27]
