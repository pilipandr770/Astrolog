import sys
import os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from unittest.mock import patch

import pytest

from app.config import Config
from app.services import translator, stripe_service


def test_language_signal_prefers_hint_then_sample():
    assert translator.language_signal({"language_hint": "uk", "language_sample": "hello there"}) == "uk"
    assert translator.language_signal({"language_sample": "hello there"}) == 'sample: "hello there"'
    assert translator.language_signal({}) is None
    assert translator.language_signal(None) is None


def test_localize_unchanged_without_signal_or_for_german():
    with patch.object(translator, "_translate") as tr:
        assert translator.localize({}, "Hallo") == "Hallo"
        assert translator.localize({"language_hint": "de"}, "Hallo") == "Hallo"
        tr.assert_not_called()


def test_localize_translates_with_signal():
    with patch.object(translator, "_translate", return_value="Hello") as tr:
        assert translator.localize({"language_hint": "en"}, "Hallo") == "Hello"
        tr.assert_called_once_with("en", "Hallo")


def test_localize_falls_back_to_original_on_error():
    with patch.object(translator, "_translate", side_effect=RuntimeError("boom")):
        assert translator.localize({"language_hint": "en"}, "Hallo") == "Hallo"


def test_price_cents_accepts_dot_and_comma():
    with patch.object(Config, "REPORT_PRICE_EUR", "9.99"):
        assert stripe_service.price_cents() == 999
    with patch.object(Config, "REPORT_PRICE_EUR", "9,99"):
        assert stripe_service.price_cents() == 999


PAYMENT = "Zahle hier:\nhttps://checkout.stripe.com/c/pay/cs_live_a1B2#fidkdWxOYHw%2Ffl%27.\nDanke!"
LINK = "https://checkout.stripe.com/c/pay/cs_live_a1B2#fidkdWxOYHw%2Ffl%27"


def test_links_never_reach_the_model_and_come_back_unchanged():
    with patch.object(translator, "_translate", return_value="Оплатите здесь:\n[[LINK1]].\nСпасибо!") as tr:
        assert translator.localize({"language_hint": "ru"}, PAYMENT) == f"Оплатите здесь:\n{LINK}.\nСпасибо!"
    sent = tr.call_args.args[1]
    assert "http" not in sent and "[[LINK1]]." in sent


@pytest.mark.parametrize("answer", ["Оплатите здесь. Спасибо!", "[[LINK1]] и ещё раз [[LINK1]]"])
def test_original_is_sent_when_the_translation_loses_a_link(answer):
    with patch.object(translator, "_translate", return_value=answer):
        assert translator.localize({"language_hint": "ru"}, PAYMENT) == PAYMENT
