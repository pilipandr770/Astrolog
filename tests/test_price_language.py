import sys
import os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from unittest.mock import MagicMock, patch

import pytest

from app.config import Config
from app.models import conversation_state
from app.services import dialog_manager, messaging, stripe_service, translator

TG = "tg:12345"


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setattr(Config, "DATABASE_PATH", str(tmp_path / "t.db"))
    from app.db import init_db
    init_db()
    translator._translate.cache_clear()


def test_fixed_texts_follow_the_customers_language(db):
    conversation_state.get_or_create(TG)
    fake = MagicMock()
    fake.messages.create.return_value = MagicMock(content=[MagicMock(type="text", text="Пришли дату рождения")])
    with patch.object(translator, "_client", return_value=fake), \
         patch.object(messaging, "telegram_api") as tg:
        messaging.send_text(TG, "Bitte sende mir dein Geburtsdatum")  # no signal yet: unchanged
        conversation_state.update(TG, language_sample="Привет, хочу гороскоп пожалуйста")
        messaging.send_text(TG, "Bitte sende mir dein Geburtsdatum")
        messaging.send_text(TG, "Schon übersetzt von Claude", localize=False)
    sent = [c.args[1] for c in tg.send_text.call_args_list]
    assert sent == ["Bitte sende mir dein Geburtsdatum", "Пришли дату рождения", "Schon übersetzt von Claude"]
    assert fake.messages.create.call_count == 1


def test_translation_failure_keeps_the_original_text():
    translator._translate.cache_clear()
    with patch.object(translator, "_client", side_effect=RuntimeError("down")):
        assert translator.localize({"language_hint": "uk"}, "Hallo") == "Hallo"
    assert translator.localize({"language_hint": "de"}, "Hallo") == "Hallo"


def test_language_follows_the_latest_real_message(db):
    state = conversation_state.get_or_create(TG)
    dialog_manager._capture_language_signal(TG, state, "Hello, I would like a horoscope")
    dialog_manager._capture_language_signal(TG, conversation_state.get_or_create(TG), "15.05.1990")
    assert conversation_state.get_or_create(TG)["language_sample"].startswith("Hello")
    dialog_manager._capture_language_signal(TG, conversation_state.get_or_create(TG), "Добрый день, а сколько это стоит?")
    assert conversation_state.get_or_create(TG)["language_sample"].startswith("Добрый")


def test_checkout_uses_the_configured_price_and_allows_promo_codes(monkeypatch):
    monkeypatch.setattr(Config, "REPORT_PRICE_EUR", "9.99")
    with patch.object(stripe_service.stripe.checkout.Session, "create",
                      return_value=MagicMock(id="cs_1", url="https://pay")) as create:
        stripe_service.create_checkout_session(TG, "https://ok", "https://no")
    kw = create.call_args.kwargs
    assert kw["line_items"][0]["price_data"]["unit_amount"] == 999
    assert kw["allow_promotion_codes"] is True
