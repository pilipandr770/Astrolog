"""
Oberfläche des Bots: Sprachwahl, Hauptmenü, Leistungen und «Meine
Bestellungen». Hier wird nur angezeigt; was ein Knopf auslöst, entscheidet
dialog_manager.

Knopf-Kennungen: "menu", "orders", "language", "lang:ru", "svc:tarot",
"go:tarot", "ord:12", "ord:12:pdf|gift|ask|del|delyes".

WhatsApp hat keine Knöpfe: dort stehen nummerierte Zeilen, und die Kennungen
werden je Kontakt gemerkt, damit eine Zahl als Knopfdruck gilt.
"""
import json
import time
from datetime import datetime
from zoneinfo import ZoneInfo

from app.config import Config
from app.models import conversation_state, orders
from app.services import bot_texts, messaging, report_generator, tarot

BERLIN = ZoneInfo("Europe/Berlin")
SERVICES = ("lal_kitab", "jyotish", "tarot", "numerology")
ICONS = {"lal_kitab": "🪐", "jyotish": "🌗", "tarot": "🔮", "numerology": "🔢"}


def _commands() -> dict:
    commands = {"/start": "start", "/menu": "menu", "menu": "menu", "меню": "menu", "menü": "menu",
                "/orders": "orders", "/language": "language", "language": "language", "язык": "language",
                "мова": "language", "sprache": "language"}
    for texts in bot_texts.TEXTS.values():
        commands[texts["btn_menu"].lower()] = "menu"
        commands[texts["btn_orders"].lower()] = "orders"
    return commands


_COMMANDS = _commands()


def command(text: str) -> str | None:
    """Getippte Befehle und die Knöpfe der festen Tastatur unten."""
    return _COMMANDS.get((text or "").strip().lower())


def code_of(state: dict | None) -> str | None:
    """Kürzel der gewählten Sprache; None, solange keine gewählt ist."""
    return report_generator.chosen_code(state or {})


def t(state: dict | None, key: str, **values) -> str:
    text = bot_texts.TEXTS[code_of(state) or "de"][key]
    return text.format(**values) if values else text


def money(state: dict | None, price: str) -> str:
    value = f"{float(price.replace(',', '.')):.2f}"
    if value.endswith(".00"):
        value = value[:-3]
    return value if code_of(state) == "en" else value.replace(".", ",")


def price_of(service: str) -> str:
    if service == "tarot":
        return Config.TAROT_PRICE_EUR
    if service == "numerology":
        return Config.NUMEROLOGY_PRICE_EUR or Config.REPORT_PRICE_EUR
    return Config.REPORT_PRICE_EUR


def chat_window(service: str) -> tuple[int, int]:
    """(Tage, Fragen) zu einem bezahlten Bericht — wie auf der Website."""
    if service == "tarot":
        return Config.CHAT_TAROT_DAYS, Config.CHAT_TAROT_QUESTIONS
    return Config.CHAT_REPORT_DAYS, Config.CHAT_REPORT_QUESTIONS


def questions_left(order: dict) -> tuple[int, int]:
    """(offene Fragen, Ende der Fragezeit als Zeitstempel)."""
    days, questions = chat_window(order["service"])
    until = order["created_at"] + days * 86400
    return (0 if time.time() >= until else max(0, questions - order["questions"])), until


def day(timestamp: int) -> str:
    return datetime.fromtimestamp(timestamp, BERLIN).strftime("%d.%m.%Y")


def services(phone: str) -> list[str]:
    return [s for s in SERVICES if s != "tarot" or tarot.is_available(phone)]


# --- Senden -------------------------------------------------------------------

def say(phone: str, state: dict | None, key: str, **values) -> None:
    messaging.send_text(phone, t(state, key, **values), localize=code_of(state) is None)


def buttons(phone: str, state: dict | None, text: str, choices: list[tuple[str, str]],
            localize: bool | None = None) -> None:
    """
    choices: (Beschriftung, Kennung oder https-Link). Texte aus bot_texts werden
    nur ohne gewählte Sprache übersetzt; localize=True für feste deutsche Sätze.
    """
    messaging.send_buttons(phone, text, choices, localize=code_of(state) is None if localize is None else localize)
    if not messaging.is_telegram(phone):
        numbered = [data for _, data in choices if not data.startswith("https://")]
        conversation_state.update(phone, menu_options=json.dumps(numbered))


def _menu_button(state) -> tuple[str, str]:
    return t(state, "btn_menu"), "menu"


# --- Ansichten ----------------------------------------------------------------

def ask_language(phone: str) -> None:
    messaging.send_buttons(phone, bot_texts.PICK_LANGUAGE, bot_texts.LANGUAGE_BUTTONS, localize=False)
    if not messaging.is_telegram(phone):
        conversation_state.update(phone, menu_options=json.dumps([data for _, data in bot_texts.LANGUAGE_BUTTONS]))


def welcome(phone: str, state: dict) -> None:
    """Nach der Sprachwahl: feste Tastatur unten (nur Telegram), dann das Menü."""
    messaging.send_keyboard(phone, t(state, "welcome"), [t(state, "btn_menu"), t(state, "btn_orders")])
    show_menu(phone, state)


def show_menu(phone: str, state: dict) -> None:
    choices = [
        (f"{ICONS[s]} {t(state, f'svc_{s}')} · {money(state, price_of(s))} €", f"svc:{s}")
        for s in services(phone)
    ]
    choices += [(t(state, "btn_orders"), "orders"), (t(state, "btn_language"), "language")]
    buttons(phone, state, t(state, "menu_title"), choices)


def show_service(phone: str, state: dict, service: str) -> None:
    days, questions = chat_window(service)
    text = t(state, f"card_{service}", price=money(state, price_of(service)),
             support=t(state, "support", days=days, questions=questions))
    buttons(phone, state, text, [(t(state, "btn_start"), f"go:{service}"), _menu_button(state)])


def show_orders(phone: str, state: dict) -> None:
    found = orders.list_for(phone)
    if not found:
        buttons(phone, state, t(state, "orders_empty"), [_menu_button(state)])
        return
    choices = [
        (f"{ICONS[o['service']]} {t(state, 'svc_' + o['service'])} · {day(o['created_at'])}", f"ord:{o['id']}")
        for o in found
    ]
    buttons(phone, state, t(state, "orders_title"), [*choices, _menu_button(state)])


def order_values(state: dict, order: dict) -> dict:
    return {"service": t(state, "svc_" + order["service"]), "date": day(order["created_at"])}


def show_order(phone: str, state: dict, order: dict) -> None:
    left, until = questions_left(order)
    chat = t(state, "chat_left", left=left, until=day(until)) if left else t(state, "chat_closed_short")
    key = f"ord:{order['id']}"
    choices = [(t(state, "btn_pdf"), f"{key}:pdf")]
    if Config.WEB_BASE_URL:
        choices.append((t(state, "btn_gift"), f"{key}:gift"))
    if left:
        choices.append((t(state, "btn_ask"), f"{key}:ask"))
    choices += [(t(state, "btn_delete"), f"{key}:del"), (t(state, "btn_orders"), "orders")]
    buttons(phone, state, t(state, "order_title", chat=chat, **order_values(state, order)), choices)


def confirm_delete(phone: str, state: dict, order: dict) -> None:
    buttons(phone, state, t(state, "delete_confirm", **order_values(state, order)),
            [(t(state, "btn_delete_yes"), f"ord:{order['id']}:delyes"),
             (t(state, "btn_orders"), "orders")])
