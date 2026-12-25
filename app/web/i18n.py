"""
Feste Texte der Website (app/web/texts/<sprache>.json) und die Namen der Karten
und Positionen. Nichts davon wird zur Laufzeit übersetzt. Die Buchzitate
bleiben englisch.
"""
import json
import os
from functools import lru_cache

from app.services import chart_svg, tarot

LANGUAGES = ("de", "ru", "uk", "en")
DEFAULT_LANGUAGE = "de"
LANGUAGE_LABELS = {"de": "Deutsch", "ru": "Русский", "uk": "Українська", "en": "English"}
_DIR = os.path.join(os.path.dirname(__file__), "texts")


@lru_cache(maxsize=None)
def texts(lang: str) -> dict:
    with open(os.path.join(_DIR, f"{lang}.json"), encoding="utf-8") as f:
        return json.load(f)


def t(lang: str, key: str) -> str:
    return texts(lang)[key]


# major_00 … major_21 in der Reihenfolge Waites (8 = Kraft, 11 = Gerechtigkeit)
_MAJOR = {
    "de": ["Der Narr", "Der Magier", "Die Hohepriesterin", "Die Herrscherin", "Der Herrscher", "Der Hierophant",
           "Die Liebenden", "Der Wagen", "Die Kraft", "Der Eremit", "Rad des Schicksals", "Gerechtigkeit",
           "Der Gehängte", "Der Tod", "Die Mäßigkeit", "Der Teufel", "Der Turm", "Der Stern", "Der Mond",
           "Die Sonne", "Das Gericht", "Die Welt"],
    "ru": ["Шут", "Маг", "Верховная Жрица", "Императрица", "Император", "Иерофант", "Влюблённые", "Колесница",
           "Сила", "Отшельник", "Колесо Фортуны", "Справедливость", "Повешенный", "Смерть", "Умеренность",
           "Дьявол", "Башня", "Звезда", "Луна", "Солнце", "Страшный суд", "Мир"],
    "uk": ["Блазень", "Маг", "Верховна Жриця", "Імператриця", "Імператор", "Ієрофант", "Закохані", "Колісниця",
           "Сила", "Відлюдник", "Колесо Фортуни", "Справедливість", "Повішений", "Смерть", "Помірність",
           "Диявол", "Вежа", "Зірка", "Місяць", "Сонце", "Страшний суд", "Світ"],
    "en": ["The Fool", "The Magician", "The High Priestess", "The Empress", "The Emperor", "The Hierophant",
           "The Lovers", "The Chariot", "Fortitude", "The Hermit", "Wheel of Fortune", "Justice",
           "The Hanged Man", "Death", "Temperance", "The Devil", "The Tower", "The Star", "The Moon",
           "The Sun", "The Last Judgment", "The World"],
}

# Ränge 1..14 (11 = Bube/Page, 14 = König)
_RANKS = {
    "de": ["Ass", "Zwei", "Drei", "Vier", "Fünf", "Sechs", "Sieben", "Acht", "Neun", "Zehn",
           "Bube", "Ritter", "Königin", "König"],
    "ru": ["Туз", "Двойка", "Тройка", "Четвёрка", "Пятёрка", "Шестёрка", "Семёрка", "Восьмёрка", "Девятка",
           "Десятка", "Паж", "Рыцарь", "Королева", "Король"],
    "uk": ["Туз", "Двійка", "Трійка", "Четвірка", "П’ятірка", "Шістка", "Сімка", "Вісімка", "Дев’ятка",
           "Десятка", "Паж", "Лицар", "Королева", "Король"],
    "en": ["Ace", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine", "Ten",
           "Page", "Knight", "Queen", "King"],
}

_SUITS = {
    "de": {"wands": "der Stäbe", "cups": "der Kelche", "swords": "der Schwerter", "pentacles": "der Münzen"},
    "ru": {"wands": "Жезлов", "cups": "Кубков", "swords": "Мечей", "pentacles": "Пентаклей"},
    "uk": {"wands": "Жезлів", "cups": "Кубків", "swords": "Мечів", "pentacles": "Пентаклів"},
    "en": {"wands": "of Wands", "cups": "of Cups", "swords": "of Swords", "pentacles": "of Pentacles"},
}

def card_name(card_id: str, lang: str) -> str:
    suit, number = card_id.rsplit("_", 1)
    if suit == "major":
        return _MAJOR[lang][int(number)]
    return f"{_RANKS[lang][int(number) - 1]} {_SUITS[lang][suit]}"


def position_name(number: int, lang: str) -> str:
    return tarot.POSITION_NAMES[lang][number - 1]


_PLANETS = {
    "de": ["Sonne", "Mond", "Mars", "Merkur", "Jupiter", "Venus", "Saturn", "Rahu", "Ketu"],
    "ru": ["Солнце", "Луна", "Марс", "Меркурий", "Юпитер", "Венера", "Сатурн", "Раху", "Кету"],
    "uk": ["Сонце", "Місяць", "Марс", "Меркурій", "Юпітер", "Венера", "Сатурн", "Раху", "Кету"],
    "en": ["Sun", "Moon", "Mars", "Mercury", "Jupiter", "Venus", "Saturn", "Rahu", "Ketu"],
}

_SIGNS = {
    "de": ["Widder", "Stier", "Zwillinge", "Krebs", "Löwe", "Jungfrau", "Waage", "Skorpion", "Schütze",
           "Steinbock", "Wassermann", "Fische"],
    "ru": ["Овен", "Телец", "Близнецы", "Рак", "Лев", "Дева", "Весы", "Скорпион", "Стрелец", "Козерог",
           "Водолей", "Рыбы"],
    "uk": ["Овен", "Телець", "Близнюки", "Рак", "Лев", "Діва", "Терези", "Скорпіон", "Стрілець", "Козеріг",
           "Водолій", "Риби"],
    "en": ["Aries", "Taurus", "Gemini", "Cancer", "Leo", "Virgo", "Libra", "Scorpio", "Sagittarius",
           "Capricorn", "Aquarius", "Pisces"],
}


def planet_name(planet: str, lang: str) -> str:
    """planet — englischer Name wie in chart_svg.PLANET_ORDER."""
    return _PLANETS[lang][chart_svg.PLANET_ORDER.index(planet)]


def sign_name(sign_index: int, lang: str) -> str:
    return _SIGNS[lang][sign_index]
