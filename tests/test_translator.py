import sys
import os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from unittest.mock import patch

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
