import sys
import os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import json
import time
from unittest.mock import patch

import pytest

from app.config import Config
from app.db import get_connection, init_db
from app.models import conversation_state, orders
from app.services import (
    bot_menu, bot_texts, claude_service, dialog_manager, gift, messaging, report_generator, stripe_service,
    telegram_api,
)

PHONE = "tg:777"


def _state():
    return conversation_state.get_or_create(PHONE)


def _say(content, type_="text", phone=PHONE):
    dialog_manager.handle_message(phone, {"phone": phone, "type": type_, "content": content})


def _press(data):
    _say(data, "button")


@pytest.fixture()
def chat(tmp_path, monkeypatch):
    """Alles, was nach außen geht, als Liste: (art, text, knöpfe)."""
    monkeypatch.setattr(Config, "DATABASE_PATH", str(tmp_path / "bot.db"))
    monkeypatch.setattr(Config, "TAROT_ENABLED", True)
    monkeypatch.setattr(Config, "REPORT_PRICE_EUR", "9.99")
    monkeypatch.setattr(Config, "TAROT_PRICE_EUR", "3.00")
    monkeypatch.setattr(Config, "NUMEROLOGY_PRICE_EUR", "")
    monkeypatch.setattr(Config, "WEB_BASE_URL", "https://web.example")
    init_db()
    sent = []
    fakes = {
        "send_text": lambda phone, text, localize=True: sent.append(("text", text, [])),
        "send_buttons": lambda phone, text, buttons, localize=True: sent.append(("buttons", text, list(buttons))),
        "send_keyboard": lambda phone, text, labels: sent.append(("keyboard", text, list(labels))),
        "send_document": lambda phone, path, name, caption="", localize=True: sent.append(("document", name, [path])),
    }
    with patch.multiple(messaging, **fakes):
        yield sent


@pytest.fixture()
def russian(chat):
    _say("Привет")
    _press("lang:ru")
    chat.clear()
    return chat


@pytest.fixture()
def stripe_calls():
    sessions = iter(f"cs_{n}" for n in range(1, 20))
    with patch.object(stripe_service, "create_checkout_session",
                      side_effect=lambda *a, **k: {"id": next(sessions), "url": "https://pay.example/x#a%2F"}), \
         patch.object(stripe_service, "get_payment_status", return_value="unpaid") as status, \
         patch.object(stripe_service, "expire_session") as expire:
        yield status, expire


def _data(sent):
    return [data for _, data in sent[-1][2]]


def test_first_contact_asks_for_the_language_then_shows_the_menu(chat):
    with patch.object(claude_service, "generate_sales_reply") as sales:
        _say("Сколько стоит гороскоп?")
    sales.assert_not_called()
    assert chat == [("buttons", bot_texts.PICK_LANGUAGE, bot_texts.LANGUAGE_BUTTONS)]

    chat.clear()
    _press("lang:ru")
    assert _state()["language"] == "Russisch"
    assert [kind for kind, _, _ in chat] == ["text", "keyboard", "buttons"]
    assert "ИИ-ассистент" in chat[0][1]
    assert chat[1][2] == ["🏠 Меню", "📂 Мои заказы"]
    assert _data(chat) == ["svc:lal_kitab", "svc:jyotish", "svc:tarot", "svc:numerology", "orders", "language"]
    assert chat[-1][2][2][0] == "🔮 Таро · 3 €"
    assert chat[-1][2][0][0] == "🪐 Лал Китаб · 9,99 €"


def test_tarot_stays_hidden_while_it_is_not_open(russian, monkeypatch):
    monkeypatch.setattr(Config, "TAROT_ENABLED", False)
    monkeypatch.setattr(Config, "TAROT_PREVIEW_PHONES", frozenset())
    _say("меню")
    assert "svc:tarot" not in _data(russian)
    _press("go:tarot")
    assert _state()["state"] != "awaiting_question"


def test_every_language_has_every_text():
    keys = set(bot_texts.TEXTS["de"])
    assert all(set(texts) == keys for texts in bot_texts.TEXTS.values())
    assert set(bot_texts.TEXTS) == set(report_generator.BOOK_LANGUAGES)


def test_service_card_names_price_and_chat_time(russian):
    _press("svc:tarot")
    assert "3 €" in russian[-1][1] and "3 дн., до 5" in russian[-1][1]
    assert _data(russian) == ["go:tarot", "menu"]


def test_numerology_from_menu_to_payment(russian, stripe_calls):
    _press("go:numerology")
    assert _state()["state"] == "awaiting_name"
    _say("Анна Петрова")                                  # Cheiro kennt nur lateinische Buchstaben
    assert _state()["state"] == "awaiting_name"
    _say("Anna Maria Berger")
    assert _state()["language_sample"] != "Anna Maria Berger"      # der Name geht nicht als Sprachprobe weiter
    _say("31.02.1990")
    assert _state()["state"] == "awaiting_num_date"
    with patch.object(report_generator, "numerology_teaser", return_value="Кратко") as teaser:
        _say("15.05.1990")
    assert teaser.call_args.args[0]["full_name"] == "Anna Maria Berger"
    assert _state()["state"] == "awaiting_payment" and _state()["stripe_session_id"] == "cs_1"
    assert "Нумерология: 9,99 €" in russian[-1][1]
    assert russian[-1][2][0] == ("💳 Оплатить 9,99 €", "https://pay.example/x#a%2F")


def test_known_birth_data_can_be_used_again(russian):
    conversation_state.update(PHONE, birth_date="1990-05-15", birth_time="unbekannt",
                              birth_place="Berlin, Mitte, Deutschland", birth_lat=52.5, birth_lon=13.4,
                              birth_tz="Europe/Berlin")
    _press("go:jyotish")
    assert _state()["state"] == "confirm_data"
    assert "15.05.1990" in russian[-1][1] and "неизвестно" in russian[-1][1]
    _press("data:keep")
    assert _state()["state"] == "awaiting_style"
    assert _data(russian) == ["style:warm", "style:humorous", "style:business", "style:romantic"]

    _press("go:lal_kitab")
    _press("data:new")
    assert _state()["state"] == "awaiting_date" and _state()["birth_date"] is None


def test_switching_services_closes_the_open_payment_page(russian, stripe_calls):
    _, expire = stripe_calls
    conversation_state.update(PHONE, state="awaiting_payment", astro_method="jyotish", stripe_session_id="cs_old")
    _press("go:tarot")
    expire.assert_called_once_with("cs_old")
    assert _state()["state"] == "awaiting_question" and _state()["stripe_session_id"] is None


def test_a_payment_that_just_arrived_is_not_thrown_away(russian, stripe_calls):
    status, expire = stripe_calls
    status.return_value = "paid"
    conversation_state.update(PHONE, state="awaiting_payment", astro_method="jyotish", stripe_session_id="cs_old")
    with patch.object(report_generator, "generate_and_send_report") as generate:
        _press("go:tarot")
    generate.assert_called_once_with(PHONE)
    expire.assert_not_called()
    assert _state()["state"] == "paid" and _state()["astro_method"] == "jyotish"


@pytest.mark.parametrize("text", ["neu", "заново"])
def test_nothing_is_reset_while_a_paid_report_is_being_written(russian, text):
    conversation_state.update(PHONE, state="paid", astro_method="jyotish", paid=1)
    with patch.object(report_generator, "generate_and_send_report") as generate:
        _say(text)
        _press("go:numerology")
    assert _state()["state"] == "paid" and _state()["astro_method"] == "jyotish"
    assert generate.call_count == 2


def _order(tmp_path, service="tarot", phone=PHONE, context="Berichtstext"):
    report = tmp_path / "r.pdf"
    report.write_bytes(b"%PDF-1.4 test")
    return orders.add(phone, service, str(report), context, {"birth_date": "1980-01-02", "style": "warm"})


def test_orders_can_be_listed_and_fetched_again(russian, tmp_path):
    _press("orders")
    assert "после первого заказа" in russian[-1][1]
    number = _order(tmp_path)
    _say("📂 Мои заказы")
    assert _data(russian) == [f"ord:{number}", "menu"]
    _press(f"ord:{number}")
    assert "Осталось вопросов: 5" in russian[-1][1]
    assert _data(russian) == [f"ord:{number}:{x}" for x in ("pdf", "gift", "ask", "del")] + ["orders"]
    _press(f"ord:{number}:pdf")
    assert russian[-1][0] == "document" and open(russian[-1][2][0], "rb").read().startswith(b"%PDF")
    _press(f"ord:{number}:gift")
    link = russian[-1][1].split()[-1]
    assert link.startswith("https://web.example/ru/gift/")
    assert gift.find(link.rsplit("/", 1)[1])["service"] == "tarot"


def test_questions_go_to_the_chosen_order_and_are_counted(russian, tmp_path):
    number = _order(tmp_path)
    conversation_state.update(PHONE, birth_date="1999-09-09")
    _press(f"ord:{number}:ask")
    state = _state()
    assert (state["state"], state["current_order"], state["astro_method"]) == ("report_sent", number, "tarot")
    assert state["last_interpretation"] == "Berichtstext" and state["birth_date"] == "1980-01-02"

    with patch.object(claude_service, "generate_post_report_reply", return_value=("Ответ", False)) as coach:
        for _ in range(7):
            _say("Что это значит для работы?")
    assert coach.call_count == Config.CHAT_TAROT_QUESTIONS
    assert orders.get(PHONE, number)["questions"] == Config.CHAT_TAROT_QUESTIONS
    assert "закончились" in russian[-1][1]


def test_questions_close_after_the_time_window(russian, tmp_path):
    number = _order(tmp_path, "jyotish")
    with get_connection() as conn:
        conn.execute("UPDATE bot_orders SET created_at = ?", (int(time.time()) - 31 * 86400,))
    _press(f"ord:{number}")
    assert f"ord:{number}:ask" not in _data(russian)
    _press(f"ord:{number}:ask")
    assert _state()["state"] != "report_sent"


def test_numerology_questions_use_the_website_rules(russian, tmp_path):
    number = _order(tmp_path, "numerology")
    _press(f"ord:{number}:ask")
    with patch.object(claude_service, "generate_consultation", return_value="Ответ") as consult, \
         patch.object(claude_service, "generate_post_report_reply") as coach:
        _say("Что значит моё число?")
    coach.assert_not_called()
    assert consult.call_args.args[1] == "Berichtstext" and russian[-1][1] == "Ответ"


def test_nobody_reaches_somebody_elses_order(russian, tmp_path):
    number = _order(tmp_path, phone="tg:1")
    for what in ("", ":pdf", ":ask", ":delyes"):
        _press(f"ord:{number}{what}")
        assert russian[-1][0] == "buttons"
    assert orders.get("tg:1", number)


def test_order_is_deleted_only_after_confirmation(russian, tmp_path):
    number = _order(tmp_path)
    _press(f"ord:{number}:ask")
    _press(f"ord:{number}:del")
    assert orders.get(PHONE, number)
    assert _data(russian)[0] == f"ord:{number}:delyes"
    _press(f"ord:{number}:delyes")
    assert orders.get(PHONE, number) is None and not os.path.exists(orders.pdf_path(number))
    state = _state()
    assert state["state"] == "sales_chat" and state["last_interpretation"] is None


def test_old_orders_disappear_after_a_year(russian, tmp_path):
    number = _order(tmp_path)
    with get_connection() as conn:
        conn.execute("UPDATE bot_orders SET created_at = ?", (int(time.time()) - 366 * 86400,))
    assert orders.list_for(PHONE) == []
    assert not os.path.exists(orders.pdf_path(number))


def test_delivered_report_becomes_an_order(russian, tmp_path):
    report = tmp_path / "r.pdf"
    report.write_bytes(b"%PDF")
    state = {**_state(), "birth_date": "1990-05-15"}
    report_generator._remember(PHONE, state, "jyotish", str(report), "Text", "2027-01-25")
    order = orders.get(PHONE, _state()["current_order"])
    assert order["service"] == "jyotish" and order["context"] == "Text"
    assert json.loads(order["data"])["report_calendar_end_date"] == "2027-01-25"


def test_whatsapp_numbers_work_like_buttons(tmp_path, monkeypatch):
    monkeypatch.setattr(Config, "DATABASE_PATH", str(tmp_path / "bot.db"))
    monkeypatch.setattr(Config, "TAROT_ENABLED", True)
    init_db()
    sent = []
    with patch.object(messaging.evolution_api, "send_text", side_effect=lambda phone, text: sent.append(text)):
        _say("Hallo", phone="49151")
        assert "1️⃣ 🇷🇺 Русский" in sent[-1]
        _say("2", phone="49151")
        assert conversation_state.get_or_create("49151")["language"] == "Deutsch"
        _say("3️⃣", phone="49151")
        assert "Tarot" in sent[-1] and "1️⃣ ▶️ Starten" in sent[-1]


def test_link_buttons_in_telegram_and_whatsapp():
    with patch.object(telegram_api.requests, "post") as post:
        telegram_api.send_buttons("5", "t", [("Pay", "https://pay.example/#x"), ("Menu", "menu")])
    rows = post.call_args.kwargs["json"]["reply_markup"]["inline_keyboard"]
    assert rows == [[{"text": "Pay", "url": "https://pay.example/#x"}], [{"text": "Menu", "callback_data": "menu"}]]
    with patch.object(messaging.evolution_api, "send_text") as send:
        messaging.send_buttons("49", "t", [("Pay", "https://pay.example/#x"), ("Menu", "menu")], localize=False)
    assert send.call_args.args[1] == "t\n\nPay: https://pay.example/#x\n1️⃣ Menu"


def test_free_contacts_get_the_report_without_a_payment_page(russian, stripe_calls, monkeypatch):
    _, expire = stripe_calls
    monkeypatch.setattr(Config, "FREE_CONTACTS", frozenset({PHONE}))
    conversation_state.update(PHONE, full_name="Anna Berger", state="awaiting_num_date")
    with patch.object(report_generator, "numerology_teaser", return_value="Кратко"), \
         patch.object(dialog_manager.threading, "Thread") as thread:
        _say("15.05.1990")
    stripe_service.create_checkout_session.assert_not_called()
    assert thread.call_args.kwargs["args"] == (PHONE,)
    state = _state()
    assert (state["state"], state["paid"], state["stripe_session_id"]) == ("paid", 0, None)
    assert "бесплатно" in russian[-1][1]

    # ein früher angebotener, noch unbezahlter Auftrag wird ebenso erstellt
    conversation_state.update(PHONE, state="awaiting_payment", stripe_session_id="cs_old")
    with patch.object(dialog_manager.threading, "Thread"):
        _say("ссылка не работает")
    expire.assert_called_once_with("cs_old")
    assert _state()["state"] == "paid"
