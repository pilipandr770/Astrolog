"""Rechnung und Buchstellen der Numerologie (app/services/numerology_book.py)."""
import json
import os
import re
import sys
from datetime import date
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest  # noqa: E402

from app.config import Config  # noqa: E402
from app.db import init_db  # noqa: E402
from app.services import claude_service, numerology_book  # noqa: E402

FORBIDDEN = re.compile(
    r"\b(death|die[ds]?|kill\w*|wound\w*(?! in their feelings)|accidents?|surgeon\w*|breakdowns?|melancholy|despondent|"
    r"assassinat\w*|fatality|blood|skeleton|scythe|tomb|fires?|explosions?|physically|illness|diseases?)\b", re.I,
)
BIRTH = date(1985, 3, 12)


def _block(analysis, block_id):
    return next(b for b in analysis["blocks"] if b["id"] == block_id)


# Die Beispiele stehen so im Buch (S. 71 und 87)
@pytest.mark.parametrize("name, totals, compound, number", [
    ("John Smith", [18, 17], 17, 8),
    ("Lloyd George", [18, 25], 16, 7),
    ("Baldwin", [22], 22, 4),
    ("Austen Chamberlain", [24, 32], 11, 2),
    ("John C. Smith", [18, 3, 17], 20, 2),
])
def test_names_are_counted_as_in_the_book(name, totals, compound, number):
    calc = numerology_book.calculate(name, BIRTH)
    assert [word["total"] for word in calc["words"]] == totals
    assert (calc["compound"], calc["name_number"]) == (compound, number)


def test_birth_number_is_the_day_alone_and_the_period_may_cross_the_new_year():
    for day, number in ((1, 1), (10, 1), (19, 1), (28, 1), (29, 2), (31, 4)):
        assert numerology_book.calculate("John", date(1990, 1, day))["birth_number"] == number
    assert numerology_book.calculate("John", date(1990, 1, 8))["period"] == [[12, 21], [2, 26]]
    assert numerology_book.calculate("John", date(1990, 12, 26))["period"] == [[12, 21], [2, 26]]
    assert numerology_book.calculate("John", date(1990, 6, 8))["period"] is None


@pytest.mark.parametrize("typed, letters", [
    ("Jürgen Groß", ["JUERGEN", "GROSS"]),
    ("José Łukasz", ["JOSE", "LUKASZ"]),
    ("  anna-maria   O’Brien ", ["ANNAMARIA", "OBRIEN"]),
])
def test_letters_outside_the_table_are_written_as_in_a_passport(typed, letters):
    assert [word for _, word in numerology_book.split_name(typed)] == letters


@pytest.mark.parametrize("typed", ["", "A", "Анна", "Anna 2", "Anna -", "a b c d e f", "A" * 31])
def test_names_the_book_cannot_count_are_refused(typed):
    with pytest.raises(ValueError):
        numerology_book.split_name(typed)


def test_the_table_has_every_letter_and_no_nine():
    letters = numerology_book.data()["letters"]
    assert "".join(sorted(letters)) == "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    assert set(letters.values()) == set(range(1, 9))


def test_every_number_up_to_52_has_a_text_and_every_omitted_piece_exists():
    book = numerology_book.data()
    for number in range(10, 53):
        assert book["same_as"].get(number, number) in book["compounds"], number
    for number, entry in book["numbers"].items():
        for piece in entry.get("omit", []):
            assert any(piece in text for text in entry["character"] + entry["luck"]), (number, piece)
    for number, entry in book["compounds"].items():
        for piece in entry.get("omit", []):
            assert piece in entry["text"], (number, piece)


def test_no_quote_about_death_or_illness_reaches_the_customer():
    book = numerology_book.data()
    quotes = [q["text"] for number in book["numbers"] for key in ("character", "luck")
              for q in numerology_book._number_block("birth", number, key)["quotes"]]
    quotes += [q["text"] for number in range(10, 53)
               for q in numerology_book._compound_block(number, [0])["quotes"]]
    quotes += [rule["text"] for rule in book["rules"].values()]
    for quote in quotes:
        assert quote and not FORBIDDEN.search(quote), quote


def test_blocks_name_each_compound_once_and_say_how_the_numbers_agree():
    analysis = numerology_book.analyze("John Smith", date(1990, 1, 2))
    json.dumps(analysis)
    assert [b["id"] for b in analysis["blocks"]] == [
        "birth", "luck", "name", "compound_18", "compound_17", "accord"]
    assert _block(analysis, "compound_17")["places"] == [1, "full"]
    assert not _block(analysis, "accord")["agree"]
    assert "muddle" in _block(analysis, "accord")["quotes"][1]["text"]

    same = numerology_book.analyze("John Smith", date(1990, 1, 8))
    assert _block(same, "accord")["agree"] and "harmony" in _block(same, "accord")["quotes"][1]["text"]
    # die Beschreibung der 8 steht nur einmal
    assert len(_block(same, "name")["quotes"]) == 1


def test_numbers_the_book_refers_elsewhere_or_does_not_reach():
    block = numerology_book._compound_block(33, [0])
    assert block["source"] == 24 and "also fortunate" in block["quotes"][0]["text"]
    long = numerology_book.analyze("Wwwwwwwwww", BIRTH)
    assert _block(long, "compound_60")["quotes"] == []


BLOCKS = [{"id": name, "facts": "F", "quotes": [{"source": "S", "text": "T"}]} for name in ("birth", "luck", "accord")]
TEXTS = {"sections": [{"id": b["id"], "translation": f"Stelle {b['id']}", "for_you": "F"} for b in BLOCKS]}
FRONT = {
    "title": "Titel", "lucky": "Dienstag, der 1. und die Farbe Blau.",
    "overview": {"strengths": "S", "attention": "A", "try": "T"},
    "themes": [{"id": "relations", "text": "Nähe", "sources": ["luck"]},
               {"id": "character", "text": "Wesen", "sources": ["birth", "accord", "erfunden"]}],
}


def _model(tmp_path, monkeypatch, *answers):
    """Antworten in der Reihenfolge der Aufrufe: erst die Buchtexte, dann der vordere Teil."""
    monkeypatch.setattr(Config, "DATABASE_PATH", str(tmp_path / "bot.db"))
    init_db()
    asked = []

    def create(**kwargs):
        asked.append(kwargs)
        return SimpleNamespace(content=[SimpleNamespace(type="tool_use", input=answers[len(asked) - 1])],
                               stop_reason="tool_use")

    monkeypatch.setattr(claude_service, "client", SimpleNamespace(messages=SimpleNamespace(create=create)))
    return asked


def test_report_has_a_warm_front_and_keeps_the_book_at_the_back(tmp_path, monkeypatch):
    asked = _model(tmp_path, monkeypatch, TEXTS, FRONT)
    result = claude_service.generate_numerology_report({"language": "Russisch"}, BLOCKS)
    assert [t["id"] for t in result["themes"]] == ["character", "relations"]      # feste Reihenfolge
    assert result["themes"][0]["sources"] == ["birth"] and not result["themes"][1]["sources"]
    assert result["lucky"].startswith("Dienstag")           # Kalendertage sind dort erlaubt
    assert set(result["texts"]) == {"birth", "luck", "accord"} and len(asked) == 2
    assert "Cheiro's Book of Numbers" in json.dumps(asked[0]["system"])
    assert "Stelle birth" in asked[1]["messages"][0]["content"]
    for call in asked:
        schema = call["tools"][0]["input_schema"]
        # sonst kommt die Liste der Abschnitte gelegentlich als Zeichenkette an
        assert call["tools"][0]["strict"] and schema["additionalProperties"] is False
        assert set(schema["required"]) == set(schema["properties"])


@pytest.mark.parametrize("wrong", ["Ваше число 6 сильное.", "Так пишет книга.", "Впереди катастрофа."])
def test_front_that_names_numbers_or_the_book_is_asked_again(tmp_path, monkeypatch, wrong):
    leaking = {**FRONT, "overview": {**FRONT["overview"], "attention": wrong}}
    asked = _model(tmp_path, monkeypatch, TEXTS, leaking, FRONT)
    result = claude_service.generate_numerology_report({"language": "Russisch"}, BLOCKS)
    assert result["overview"]["attention"] == "A" and len(asked) == 3


@pytest.mark.parametrize("texts, front", [
    ({"sections": TEXTS["sections"][:2]}, FRONT),
    (TEXTS, {k: v for k, v in FRONT.items() if k != "themes"}),
    (TEXTS, {**FRONT, "overview": {"strengths": "S"}}),
])
def test_report_must_be_complete(tmp_path, monkeypatch, texts, front):
    _model(tmp_path, monkeypatch, texts, front, front)
    with pytest.raises(ValueError):
        claude_service.generate_numerology_report({"language": "Russisch"}, BLOCKS)


def test_running_head_keeps_the_apostrophe():
    """Im <style> des PDF würde ein maskiertes Apostroph als &#39; gedruckt."""
    from jinja2 import Environment, FileSystemLoader

    folder = Path(__file__).parent.parent / "app" / "templates"
    env = Environment(loader=FileSystemLoader(folder), autoescape=True)
    html = env.get_template("report_base.html").render(
        method_label="Cheiro's Book of Numbers", birth_data={"date": "24.04.1990"}, fixed={})
    assert 'content: "Cheiro’s Book of Numbers";' in html
