import sys
import os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import json
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from app.config import Config
from app.db import init_db
from app.models import conversation_state
from app.services import (
    claude_service, dialog_manager, messaging, report_generator, stripe_service, tarot, telegram_api,
    translator,
)

PHONE = "tg:555"


def _state():
    return conversation_state.get_or_create(PHONE)


def _say(content, type_="text"):
    dialog_manager.handle_message(PHONE, {"phone": PHONE, "type": type_, "content": content})


@pytest.fixture()
def db(tmp_path, monkeypatch):
    monkeypatch.setattr(Config, "DATABASE_PATH", str(tmp_path / "bot.db"))
    monkeypatch.setattr(Config, "TAROT_ENABLED", True)
    monkeypatch.setattr(Config, "TAROT_PRICE_EUR", "4.99")
    monkeypatch.setattr(dialog_manager, "_capture_language_signal", lambda *a: None)
    init_db()
    conversation_state.get_or_create(PHONE)
    conversation_state.update(PHONE, language="Deutsch")


def _fake_reading(spread):
    """So kommt die fertige Legung aus generate_tarot_reading."""
    return {
        "title": "Deine Legung",
        "labels": {k: k for k in claude_service._LABELS},
        "overview": {"strengths": "Stark.", "attention": "Acht geben.", "try": "Probier es."},
        "cards": [
            {"position_name": f"P{c['number']}", "position_meaning": "M", "card_name": c["name"],
             "translation": "T", "for_you": "F <b>", "front": f"Warm {c['number']}."}
            for c in spread
        ],
        "summary": "Erster Absatz.\nZweiter Absatz.",
    }


def _fake_answers(spread):
    """Die beiden Antworten des Modells: Anhang, dann vorderer Teil."""
    back = _fake_reading(spread)
    back = {"labels": back["labels"],
            "cards": [{k: v for k, v in c.items() if k != "front"} for c in back["cards"]]}
    front = {
        "title": "Deine Legung", "overview": {"strengths": "S", "attention": "A", "try": "T"},
        "cards": [{"number": c["number"], "text": f"Warm {c['number']}."} for c in spread],
        "summary": "Alles zusammen.",
    }
    return back, front


def _answering(*inputs):
    replies = [SimpleNamespace(content=[SimpleNamespace(type="tool_use", input=i)], stop_reason="tool_use")
               for i in inputs]
    return patch.object(claude_service.client.messages, "create", side_effect=replies)


def test_book_data_is_complete():
    ids = tarot.card_ids()
    assert len(ids) == len(set(ids)) == 78
    data = tarot._load()
    assert [p["number"] for p in data["positions"]] == list(range(1, 11))
    for card in data["cards"]:
        assert card["upright"] and card["reversed"], card["id"]
        assert os.path.exists(os.path.join(tarot.IMAGE_DIR, f"{card['id']}.jpg")), card["id"]


def test_shuffle_uses_every_card_once():
    deck = tarot.shuffle_deck()
    assert sorted(card_id for card_id, _ in deck) == sorted(tarot.card_ids())
    assert {turned for _, turned in deck} <= {True, False}


def test_spread_takes_the_meaning_that_matches_the_orientation():
    cards = tarot.spread([["major_00", False], ["major_00", True]])
    assert cards[0]["meaning"].startswith("Folly, mania")
    assert cards[1]["meaning"].startswith("Negligence, absence")
    assert [c["position"] for c in cards] == ["What covers him", "What crosses him"]


def test_tarot_is_off_unless_enabled_or_previewing(monkeypatch):
    monkeypatch.setattr(Config, "TAROT_ENABLED", False)
    monkeypatch.setattr(Config, "TAROT_PREVIEW_PHONES", frozenset({"tg:1"}))
    assert tarot.is_available("tg:1")
    assert not tarot.is_available("tg:2")


@pytest.mark.parametrize("enabled", [True, False])
def test_sales_role_offers_tarot_only_when_available(db, monkeypatch, enabled):
    monkeypatch.setattr(Config, "TAROT_ENABLED", enabled)
    monkeypatch.setattr(Config, "TAROT_PREVIEW_PHONES", frozenset())
    reply = SimpleNamespace(content=[SimpleNamespace(type="text", text="Hallo")], stop_reason="end_turn")
    with patch.object(claude_service.client.messages, "create", return_value=reply) as create:
        claude_service.generate_sales_reply({"phone": PHONE}, [], "Hi")

    kwargs = create.call_args.kwargs
    enum = kwargs["tools"][0]["input_schema"]["properties"]["method"]["enum"]
    assert ("tarot" in enum) is enabled
    assert ("TAROT-LEGUNG" in kwargs["system"]) is enabled
    # das gemeinsame Tool bleibt unverändert (Felix nutzt ASTRO_METHODS)
    assert "tarot" not in claude_service.START_INTAKE_TOOL["input_schema"]["properties"]["method"]["enum"]


def test_whole_path_question_shuffle_draw_payment_link(db):
    conversation_state.update(PHONE, state="sales_chat", ai_notice_at="x")
    with patch.object(claude_service, "generate_sales_reply", return_value=("Gern!", True, "tarot")), \
         patch.object(messaging, "send_text") as send_text, \
         patch.object(messaging, "send_buttons") as send_buttons, \
         patch.object(messaging, "send_image") as send_image, \
         patch.object(claude_service, "generate_tarot_teaser", return_value="Teaser"), \
         patch.object(dialog_manager.stripe_service, "create_checkout_session",
                      return_value={"id": "cs_1", "url": "https://pay.example/1"}) as checkout:
        _say("Ich möchte Tarot")
        assert _state()["state"] == "awaiting_question"

        _say("Soll ich den Job wechseln?")
        assert _state()["state"] == "awaiting_draw"
        first_deck = _state()["tarot_deck"]
        send_buttons.assert_called_once()

        _say("tarot:shuffle", "button")
        deck = json.loads(_state()["tarot_deck"])
        assert json.dumps(deck) != first_deck

        _say("tarot:draw", "button")
        state = _state()
        assert state["state"] == "awaiting_payment"
        assert json.loads(state["tarot_spread"]) == deck[:10]
        assert state["stripe_session_id"] == "cs_1"
        send_image.assert_called_once()
        assert checkout.call_args.kwargs["price_eur"] == "4.99"
        assert "Tarot" in checkout.call_args.kwargs["product_name"]
        # der Zahlungslink steckt in einem Knopf, nicht im Text
        _, payment_message, choices = send_buttons.call_args.args
        assert "Tarot: 4,99 €" in payment_message and "Soll ich den Job wechseln?" in payment_message
        assert "https://" not in payment_message
        assert choices[0] == ("💳 Bezahlen: 4,99 €", "https://pay.example/1")

        # ein zweiter Druck auf "ziehen" ändert die bezahlte Legung nicht
        _say("tarot:draw", "button")
        assert json.loads(_state()["tarot_spread"]) == deck[:10]


@pytest.mark.parametrize("word, expected", [
    ("1", "awaiting_draw"), ("Перемешать колоду!", "awaiting_draw"), ("2️⃣", "awaiting_payment"),
    ("вытянуть", "awaiting_payment"), ("was passiert hier eigentlich gerade", "awaiting_draw"),
])
def test_cards_can_be_shuffled_and_drawn_without_buttons(db, word, expected):
    conversation_state.update(PHONE, state="awaiting_draw", astro_method="tarot", ai_notice_at="x",
                              tarot_question="Was nun?", tarot_deck=json.dumps(tarot.shuffle_deck()))
    with patch.object(messaging, "send_text"), patch.object(messaging, "send_buttons"), \
         patch.object(messaging, "send_image"), \
         patch.object(claude_service, "generate_tarot_teaser", return_value="Teaser"), \
         patch.object(dialog_manager, "_send_payment_link"):
        _say(word)
    assert _state()["state"] == expected


def test_old_button_after_the_reading_does_nothing(db):
    conversation_state.update(PHONE, state="report_sent", astro_method="tarot", ai_notice_at="x")
    with patch.object(dialog_manager, "_handle_post_report_chat") as coach, \
         patch.object(messaging, "send_text") as send_text:
        _say("tarot:draw", "button")
    coach.assert_not_called()
    send_text.assert_not_called()


def test_renewal_asks_for_a_new_question(db):
    conversation_state.update(PHONE, state="report_sent", astro_method="tarot", ai_notice_at="x",
                              paid=1, tarot_question="Alt?", tarot_spread="[]", last_interpretation="Text")
    with patch.object(claude_service, "generate_post_report_reply", return_value=("Gern!", True)), \
         patch.object(messaging, "send_text"):
        _say("Ja, neue Legung bitte")
    state = _state()
    assert state["state"] == "awaiting_question"
    assert state["paid"] == 0 and state["tarot_spread"] is None


def test_paid_tarot_reading_is_delivered_as_pdf(db, tmp_path, monkeypatch):
    monkeypatch.setattr(report_generator, "REPORTS_DIR", str(tmp_path))
    drawn = tarot.shuffle_deck()[:10]
    conversation_state.update(PHONE, state="paid", paid=1, astro_method="tarot",
                              tarot_question="Was <nun>?", tarot_spread=json.dumps(drawn))
    with patch.object(claude_service, "generate_tarot_reading",
                      side_effect=lambda state, question, spread: _fake_reading(spread)), \
         patch.object(translator, "localize", side_effect=lambda state, text: text), \
         patch.object(messaging, "send_document") as send_document:
        assert report_generator.generate_and_send_report(PHONE)

    pdf_path = send_document.call_args.args[1]
    with open(pdf_path, "rb") as f:
        assert f.read(4) == b"%PDF"
    state = _state()
    assert state["state"] == "report_sent"
    assert tarot.spread(drawn)[0]["meaning"] in state["last_interpretation"]


def test_incomplete_reading_is_rejected(db):
    block = SimpleNamespace(type="tool_use", input={"title": "x", "cards": []})
    reply = SimpleNamespace(content=[block], stop_reason="max_tokens")
    with patch.object(claude_service.client.messages, "create", return_value=reply):
        with pytest.raises(ValueError):
            claude_service.generate_tarot_reading({}, "Frage?", tarot.spread(tarot.shuffle_deck()[:10]))


def test_number_and_reversed_marker_are_not_printed_twice(db):
    spread = tarot.spread(tarot.shuffle_deck()[:10])
    back, front = _fake_answers(spread)
    back["cards"][0].update(position_name="1. Was dich umgibt", card_name="Der Magier (umgekehrt)")
    with _answering(back, front):
        result = claude_service.generate_tarot_reading({}, "Frage?", spread)
    assert result["cards"][0]["position_name"] == "Was dich umgibt"
    assert result["cards"][0]["card_name"] == "Der Magier"


def test_the_front_is_written_from_the_translations_and_put_on_each_card(db):
    spread = tarot.spread(tarot.shuffle_deck()[:10])
    with _answering(*_fake_answers(spread)) as create:
        result = claude_service.generate_tarot_reading({}, "Frage?", spread)
    assert [c["front"] for c in result["cards"]] == [f"Warm {n}." for n in range(1, 11)]
    assert result["cards"][0]["translation"] == "T" and result["overview"]["try"] == "T"
    front = create.call_args_list[1].kwargs
    assert "Frage?" in front["messages"][0]["content"] and "Abschnitt 10" in front["messages"][0]["content"]
    assert front["tools"][0]["name"] == "write_front" and front["tools"][0]["strict"]


@pytest.mark.parametrize("wrong", ["Диана, эта карта зовёт вас.", "Уэйт пишет так.", "Впереди разорение."])
def test_front_that_talks_about_cards_is_asked_again(db, wrong):
    spread = tarot.spread(tarot.shuffle_deck()[:10])
    back, front = _fake_answers(spread)
    with _answering(back, {**front, "summary": wrong}, front) as create:
        result = claude_service.generate_tarot_reading({}, "Frage?", spread)
    assert result["summary"] == "Alles zusammen." and create.call_count == 3


def test_a_front_without_all_ten_cards_is_rejected(db):
    spread = tarot.spread(tarot.shuffle_deck()[:10])
    back, front = _fake_answers(spread)
    short = {**front, "cards": front["cards"][:9]}
    with _answering(back, short, short), pytest.raises(ValueError):
        claude_service.generate_tarot_reading({}, "Frage?", spread)


@pytest.mark.parametrize("payment_status, status, expected", [
    ("paid", "complete", "paid"),
    ("no_payment_required", "complete", "paid"),  # 100-%-Aktionscode
    ("no_payment_required", "open", "no_payment_required"),
    ("unpaid", "open", "unpaid"),
])
def test_free_checkout_counts_as_paid_only_when_completed(payment_status, status, expected):
    session = SimpleNamespace(payment_status=payment_status, status=status)
    with patch.object(stripe_service, "get_session", return_value=session):
        assert stripe_service.get_payment_status("cs_1") == expected


@pytest.mark.parametrize("state", [{"language_hint": "ru"}, {"language_sample": "Привет"}])
def test_russian_customers_are_addressed_formally(state):
    assert "вы" in claude_service._language_directive(state)
    assert "вы / Ви" in translator._SYSTEM


def test_telegram_button_press_is_parsed():
    update = {"update_id": 1, "callback_query": {
        "id": "99", "data": "tarot:shuffle", "message": {"message_id": 5, "chat": {"id": 555}},
    }}
    message = telegram_api.extract_incoming_message(update)
    assert message["phone"] == PHONE
    assert (message["type"], message["content"], message["callback_id"]) == ("button", "tarot:shuffle", "99")


def test_whatsapp_gets_numbered_choices_instead_of_buttons():
    with patch.object(messaging, "_localized", side_effect=lambda phone, text, localize: text), \
         patch.object(messaging.evolution_api, "send_text") as send:
        messaging.send_buttons("491", "Wähle:", dialog_manager.TAROT_BUTTONS)
    assert "1️⃣ 🔀 Karten mischen" in send.call_args.args[1]
    assert "2️⃣ ✋ Karten ziehen" in send.call_args.args[1]


def test_each_position_gets_its_own_name_for_the_model():
    cards = tarot.spread(tarot.shuffle_deck()[:10])
    blocks = [claude_service._tarot_card_block(c) for c in cards]
    assert "Du selbst" in blocks[6] and all("Du selbst" not in b for i, b in enumerate(blocks) if i != 6)
    fixed = claude_service._tarot_card_block({**cards[0], "display_position": "Що на вас впливає", "display_name": "Вежа"})
    assert "Що на вас впливає" in fixed and "Вежа" in fixed
