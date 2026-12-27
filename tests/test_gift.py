"""Geschenk-Ausgabe: Eingaben, Seiten der Website und der Link aus dem Bot."""
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest

from app.config import Config
from app.services import gift, messaging, pdf_generator, stripe_service
from tests.test_web import _buy, _client, _csrf, _drawn, _get, _post, site  # noqa: F401


@pytest.fixture()
def made(monkeypatch):
    calls = []

    def build(source, lang, kind, name, occasion, greeting, sender):
        calls.append((os.path.basename(source), lang, kind, name, occasion, greeting, sender))
        return b"%PDF-1.4 gift"

    monkeypatch.setattr(pdf_generator, "gift_pdf", build)
    return calls


def test_input_is_cleaned():
    assert gift.clean("  Anna \x00 Maria\n ", 40) == "Anna Maria"
    assert gift.clean("Оля 🎂❤️", 40) == "Оля ❤"
    assert gift.clean("a\r\n\r\n\r\n\r\nb  c", 500, lines=True) == "a\n\nb c"
    assert gift.clean("x" * 100, 40) == "x" * 40


@pytest.mark.parametrize("text, lang", [
    ("Ваш путь открыт, перемены рядом", "ru"), ("Ваш шлях відкритий, зміни поруч і ось їх", "uk"),
    ("Du bist auf dem Weg, und das ist gut", "de"), ("You are on your way and the road is open", "en"),
    ("Twoja droga jest otwarta i pełna dobrych spotkań", "en"),
    ("La force de ton signe est la patience, et le courage du cœur t'accompagne toute cette année nouvelle", "en"),
])
def test_language_of_a_report(text, lang):
    assert pdf_generator.language_of(text) == lang


def test_gift_from_a_paid_reading(site, made):
    client = _client(site)
    reading_id = _drawn(client)
    assert 'id="gift"' not in _get(client, f"/de/reading/{reading_id}").get_data(as_text=True)
    _buy(client, reading_id)
    site.paid = True
    _get(client, f"/de/reading/{reading_id}/status")

    page = _get(client, f"/de/reading/{reading_id}").get_data(as_text=True)
    assert f'action="/de/reading/{reading_id}/gift"' in page
    answer = _post(client, f"/de/reading/{reading_id}/gift", name=" Anna ", occasion="birthday",
                   greeting="Alles Gute!", sender="Max")
    assert answer.status_code == 200 and answer.mimetype == "application/pdf"
    assert "gift.pdf" in answer.headers["Content-Disposition"]
    assert made == [(f"{reading_id}.pdf", "de", "tarot", "Anna", "birthday", "Alles Gute!", "Max")]

    missing = _post(client, f"/de/reading/{reading_id}/gift", name="  ")
    assert "gift=name" in missing.headers["Location"]
    assert "gib einen Namen" in _get(client, f"/de/reading/{reading_id}?gift=name").get_data(as_text=True)
    # fremder Besucher, fremde Legung
    stranger = _client(site)
    assert _post(stranger, f"/de/reading/{reading_id}/gift", name="Eve").status_code == 404
    assert len(made) == 1


def test_link_from_the_bot(site, made, tmp_path, monkeypatch):
    sent = []
    monkeypatch.setattr(messaging, "send_text", lambda phone, text: sent.append((phone, text)))
    report = tmp_path / "report_tg.pdf"
    report.write_bytes(b"%PDF-1.4")
    gift.offer("tg:42", str(report), "Ваш путь открыт, перемены рядом", "jyotish")
    phone, text = sent[0]
    path = text.split("https://astro.example")[1]
    token = path.rsplit("/", 1)[1]
    assert phone == "tg:42" and path == f"/ru/gift/{token}" and "tg" not in token.lower()[:3]

    client = _client(site)
    page = client.get(path, base_url="https://localhost")
    assert page.status_code == 200 and page.headers["X-Robots-Tag"] == "noindex"
    assert "Личный гороскоп Джйотиш" in page.get_data(as_text=True)
    report.unlink()     # die Kopie bleibt, auch wenn der Bot das Original ersetzt
    answer = _post(client, path, csrf=_csrf(client), name="Оля", occasion="nonsense")
    assert answer.mimetype == "application/pdf"
    assert made[-1][1:5] == ("ru", "jyotish", "Оля", "gift")

    assert _get(client, "/ru/gift/unbekannt-unbekannt-123").status_code == 404
    later = time.time() + (gift.LINK_DAYS + 1) * 86400
    monkeypatch.setattr(gift.time, "time", lambda: later)
    assert _get(client, path).status_code == 404


def test_no_link_without_website(monkeypatch):
    monkeypatch.setattr(Config, "WEB_BASE_URL", "")
    monkeypatch.setattr(messaging, "send_text", lambda *a: pytest.fail("keine Nachricht erwartet"))
    gift.offer("tg:1", "gibt-es-nicht.pdf", "Text", "tarot")
