"""
Numerologie nach einem Buch im Gemeineigentum: Cheiro's Book of Numbers
(docs/numerology_numbers.yaml).

Der Code rechnet die Zahlen aus Name und Geburtsdatum und wählt die Stellen
aus dem Buch. Das Sprachmodell übersetzt und erklärt sie nur — Zitate kommen
immer von hier.
"""
import os
import unicodedata
from datetime import date
from functools import lru_cache

import yaml

from app.services.jyotish_book import excerpt

_FILE = os.path.join(os.path.dirname(__file__), "..", "..", "docs", "numerology_numbers.yaml")
MAX_WORDS = 5
MAX_LETTERS = 30        # je Wort
# Buchstaben, die NFKD nicht zerlegt, und deutsche Umlaute wie im Reisepass
_TRANSLITERATION = str.maketrans({
    "Ä": "AE", "Ö": "OE", "Ü": "UE", "ẞ": "SS", "Æ": "AE", "Ø": "OE", "Œ": "OE", "Ł": "L", "Đ": "D",
})


@lru_cache(maxsize=None)
def data() -> dict:
    with open(_FILE, encoding="utf-8") as f:
        return yaml.safe_load(f)


def reduce(number: int) -> int:
    while number > 9:
        number = sum(int(digit) for digit in str(number))
    return number


def split_name(name: str) -> list[tuple[str, str]]:
    """[(Wort wie eingegeben, gerechnete Buchstaben A-Z)]; ValueError, wenn das
    Buch für ein Zeichen keinen Wert hat."""
    words = []
    for raw in name.split():
        upper = unicodedata.normalize("NFC", raw).upper().translate(_TRANSLITERATION)
        letters = "".join(
            c for c in unicodedata.normalize("NFKD", upper)
            if not unicodedata.combining(c) and c not in "-'’."
        )
        if not (0 < len(letters) <= MAX_LETTERS and all(c in data()["letters"] for c in letters)):
            raise ValueError(raw)
        words.append((raw, letters))
    if not 1 <= len(words) <= MAX_WORDS or sum(len(letters) for _, letters in words) < 2:
        raise ValueError(name)
    return words


def _within(day: date, period: list) -> bool:
    start, end = (tuple(edge) for edge in period)
    now = (day.month, day.day)
    # manche Zeiträume reichen über den Jahreswechsel
    return start <= now <= end if start <= end else now >= start or now <= end


def calculate(name: str, birth: date) -> dict:
    """Wort für Wort wie im Buch: jede Summe auf eine Ziffer, dann die Ziffern
    der Wörter zur zusammengesetzten Zahl des ganzen Namens addiert."""
    values = data()["letters"]
    words = []
    for raw, letters in split_name(name):
        pairs = [[c, values[c]] for c in letters]
        total = sum(value for _, value in pairs)
        words.append({"word": raw, "letters": pairs, "total": total, "single": reduce(total)})
    compound = words[0]["total"] if len(words) == 1 else sum(word["single"] for word in words)
    number = reduce(birth.day)
    period = next((p for p in data()["numbers"][number]["periods"] if _within(birth, p)), None)
    return {
        "words": words, "compound": compound, "name_number": reduce(compound),
        "birth_day": birth.day, "birth_number": number, "period": period,
    }


def _quotes(entry: dict, key: str) -> list[dict]:
    return [{"pages": entry["pages"], "text": excerpt(text, entry.get("omit", []))} for text in entry[key]]


def _rule(key: str) -> dict:
    rule = data()["rules"][key]
    return {"pages": rule["pages"], "text": rule["text"]}


def _number_block(block_id: str, number: int, key: str) -> dict:
    entry = data()["numbers"][number]
    quotes = _quotes(entry, key)
    return {
        "id": block_id, "kind": block_id, "number": number, "quotes": quotes,
        "omitted": any(piece in text for piece in entry.get("omit", []) for text in entry[key]),
    }


def _compound_block(number: int, places: list) -> dict:
    source = data()["same_as"].get(number, number)
    entry = data()["compounds"].get(source)
    quotes = [{"pages": entry["pages"], "text": excerpt(entry["text"], entry.get("omit", []))}] if entry else []
    return {
        "id": f"compound_{number}", "kind": "compound", "number": number, "source": source,
        "places": places, "quotes": quotes, "omitted": bool(entry and entry.get("omit")),
    }


def analyze(name: str, birth: date) -> dict:
    """calc: die Rechnung; blocks: die Abschnitte des Berichts mit ihren Zitaten."""
    calc = calculate(name, birth)
    born, named = calc["birth_number"], calc["name_number"]
    same = born == named

    character = _number_block("name", named, "character")
    rule = _rule("single_and_compound")
    name_block = {
        **character, "same": same,
        # gleiche Zahl: die Beschreibung steht schon bei der Geburtszahl
        "quotes": [rule] if same else [rule, *character["quotes"]],
        "omitted": character["omitted"] and not same,
    }

    # zusammengesetzte Zahlen: je Wort und für den ganzen Namen, gleiche zusammengefasst
    places: dict[int, list] = {}
    for index, word in enumerate(calc["words"]):
        places.setdefault(word["total"], []).append(index)
    if len(calc["words"]) > 1:
        places.setdefault(calc["compound"], []).append("full")

    blocks = [
        _number_block("birth", born, "character"),
        _number_block("luck", born, "luck"),
        name_block,
        # einstellige Summen sind keine zusammengesetzten Zahlen
        *[_compound_block(number, where) for number, where in places.items() if number >= 10],
        {
            "id": "accord", "kind": "accord", "agree": same, "omitted": False,
            "quotes": [_rule("birth_and_name"), _rule("agree" if same else "disagree")],
        },
    ]
    return {"calc": calc, "blocks": blocks}
