"""
Tarot nach A. E. Waite, "The Pictorial Key to the Tarot" (1911), Karten von
Pamela Colman Smith (1909) — beides gemeinfrei. Alle Deutungen und die zehn
Positionen des keltischen Kreuzes stehen wörtlich in docs/tarot_cards.json
(aus der Wikisource-Abschrift). Welche Deutung zu welcher Karte gehört,
entscheidet ausschließlich dieser Code, nicht das Sprachmodell.
"""
import json
import os
import secrets
from functools import lru_cache

from app.config import Config

_ROOT = os.path.join(os.path.dirname(__file__), "..", "..")
DATA_PATH = os.path.join(_ROOT, "docs", "tarot_cards.json")
IMAGE_DIR = os.path.abspath(os.path.join(_ROOT, "app", "static", "tarot"))

METHOD = "tarot"
SPREAD_SIZE = 10
SOURCE_LINE = "A. E. Waite, The Pictorial Key to the Tarot (1911)"

# Die zehn Plätze des keltischen Kreuzes, an die fragende Person gerichtet
POSITION_NAMES = {
    "de": ["Was auf dich wirkt", "Was dir entgegensteht", "Dein Ziel", "Das Fundament", "Was hinter dir liegt",
           "Was auf dich zukommt", "Du selbst", "Dein Umfeld", "Hoffnungen und Befürchtungen",
           "Worauf es hinausläuft"],
    "ru": ["Что на вас влияет", "Что вам препятствует", "Ваша цель", "Основа дела", "Уходящее",
           "Приближающееся", "Вы сами", "Ваше окружение", "Надежды и опасения", "Чем всё завершится"],
    "uk": ["Що на вас впливає", "Що вам перешкоджає", "Ваша мета", "Основа справи", "Те, що минає",
           "Те, що наближається", "Ви самі", "Ваше оточення", "Надії та побоювання", "Чим усе завершиться"],
    "en": ["What covers you", "What crosses you", "Your aim", "The foundation", "What is behind you",
           "What is before you", "Yourself", "Your surroundings", "Hopes and fears", "What will come"],
}

# Im Bericht stehen die zehn Plätze in vier Kapiteln; die Überschriften kommen
# mit der Legung in der Sprache des Kunden (labels)
CHAPTERS = (("now", (1, 2, 7, 8)), ("past", (4, 5)), ("ahead", (3, 6)), ("outcome", (9, 10)))


def paragraphs(text: str) -> list[str]:
    return [p.strip() for p in (text or "").split("\n") if p.strip()]


def overview_parts(reading: dict) -> list[dict]:
    """„Das Wichtigste“ als Blöcke; ältere Legungen haben nur einen Fließtext."""
    overview = reading.get("overview") or ""
    if isinstance(overview, dict):
        return [{"heading": reading["labels"][part], "paragraphs": paragraphs(overview[part])}
                for part in ("strengths", "attention", "try") if overview.get(part)]
    return [{"heading": "", "paragraphs": paragraphs(overview)}] if overview else []


# Echter Zufall (os.urandom), keine vorhersagbare Folge
_random = secrets.SystemRandom()


def is_available(phone: str) -> bool:
    """Für alle (TAROT_ENABLED) oder nur für einzelne Test-Kontakte."""
    return Config.TAROT_ENABLED or phone in Config.TAROT_PREVIEW_PHONES


@lru_cache(maxsize=None)
def _load() -> dict:
    with open(DATA_PATH, encoding="utf-8") as f:
        data = json.load(f)
    data["by_id"] = {c["id"]: c for c in data["cards"]}
    return data


def card_ids() -> list[str]:
    return [c["id"] for c in _load()["cards"]]


def shuffle_deck() -> list[list]:
    """Neu gemischte Karten: [[card_id, umgekehrt], ...]. Waite lässt beim
    Mischen einen Teil der Karten um 180° drehen."""
    ids = card_ids()
    _random.shuffle(ids)
    return [[card_id, _random.random() < 0.5] for card_id in ids]


def spread(drawn: list) -> list[dict]:
    """Aus den gezogenen [card_id, umgekehrt]-Paaren die volle Legung mit
    Position, Kartenname, Deutung aus dem Buch und Bildpfad."""
    data = _load()
    result = []
    for position, (card_id, is_reversed) in zip(data["positions"], drawn):
        card = data["by_id"][card_id]
        result.append({
            "number": position["number"],
            "position": position["title"],
            "position_text": position["text"],
            "card_id": card_id,
            "name": card["name"],
            "reversed": bool(is_reversed),
            "meaning": card["reversed" if is_reversed else "upright"],
            "image": os.path.join(IMAGE_DIR, f"{card_id}.jpg"),
        })
    return result
