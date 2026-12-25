"""Auswahl der Buchstellen zu einer Karte (app/services/jyotish_book.py)."""
import json
import os
import re
import sys
from datetime import date

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.services import jyotish_book  # noqa: E402

FORBIDDEN = re.compile(
    r"\b(blind|diseases?|dumb|mad|idiot|deaf|wound\w*|sons?|defective|mote|eyes?|appetite|indinstinct|"
    r"die|dies|death|kill\w*|child\w*|sick\w*)\b", re.I,
)
TODAY = date(2026, 6, 1)


def _chart(lagna: int, **signs):
    """Häuser wie aus ephemeris.assign_houses: jeder Planet in einem Zeichen."""
    default = {"Sun": 0, "Moon": 1, "Mars": 2, "Mercury": 3, "Jupiter": 4, "Venus": 5, "Saturn": 6,
               "Rahu": 7, "Ketu": 1}
    return {
        planet: {"sign_index": sign, "degree": 10.0, "longitude": sign * 30 + 10.0, "house": (sign - lagna) % 12 + 1}
        for planet, sign in {**default, **signs}.items()
    }


def _block(analysis, block_id):
    return next(b for b in analysis["blocks"] if b["id"] == block_id)


def test_no_quote_about_illness_or_children_reaches_the_customer():
    for lagna in range(12):
        for shift in range(12):
            signs = {planet: (lagna + shift) % 12 for planet in jyotish_book.HOUSE_PLANETS}
            for block in jyotish_book.analyze(_chart(lagna, **signs), date(1985, 3, 12), TODAY)["blocks"]:
                for quote in block["quotes"]:
                    assert not FORBIDDEN.search(quote["text"]), (lagna, shift, block["id"], quote["text"])


def test_every_omitted_piece_exists_in_its_entry():
    for planet, data in jyotish_book.bhava_data()["planets"].items():
        for house, entry in data["houses"].items():
            texts = [entry["quote"], *entry.get("signs", {}).values(), entry.get("note", {}).get("quote", "")]
            for piece in entry.get("omit", []):
                assert any(piece in text for text in texts), (planet, house, piece)


def test_excerpt_marks_what_is_left_out():
    assert jyotish_book.excerpt("will have no sons and will be poor", ["have no sons and will"]) == "will […] be poor"
    assert jyotish_book.excerpt("very rich", ["very rich"]) == ""
    assert jyotish_book.excerpt("very rich", []) == "very rich"


def test_every_chart_gets_a_complete_json_analysis():
    for lagna in range(12):
        for moon in range(12):
            analysis = jyotish_book.analyze(_chart(lagna, Moon=moon), date(1970, 1, 15), TODAY)
            json.dumps(analysis)
            assert [b["id"] for b in analysis["blocks"]] == [
                "lagna", "maha", "antar", "rules", *jyotish_book.HOUSE_PLANETS, "strength"]
            assert sum(part["current"] for part in analysis["antardashas"]) == 1
            assert _block(analysis, "lagna")["quotes"]


def test_rising_sign_decides_the_verdict():
    assert jyotish_book.verdict("Aries", "Jupiter") == "good"
    assert jyotish_book.verdict("Aries", "Saturn") == "evil"
    assert jyotish_book.verdict("Aries", "Moon") == ""
    assert jyotish_book.verdict("Gemini", "Sun") == "variant"
    analysis = jyotish_book.analyze(_chart(0), date(1985, 3, 12), TODAY)
    assert "Mesha Lagna" in _block(analysis, "lagna")["quotes"][0]["text"]


def test_house_quote_follows_the_house_and_the_reference():
    # Widder steigt auf, Mars im 3. Zeichen = 3. Haus: das Buch verweist auf die Sonne
    block = _block(jyotish_book.analyze(_chart(0), date(1985, 3, 12), TODAY), "Mars")
    assert block["house"] == 3
    assert "same effects as the Sun" in block["quotes"][0]["text"]
    assert "intelligent and powerful" in block["quotes"][1]["text"]


def test_dignity():
    assert jyotish_book.dignity("Sun", 0) == "exalted"
    assert jyotish_book.dignity("Sun", 6) == "debilitated"
    assert jyotish_book.dignity("Sun", 4) == "own"
    assert jyotish_book.dignity("Sun", 1) == ""


def test_disputed_planet_carries_the_translators_objection():
    # Krebs: das Buch nennt Mars gut und schlecht, der Übersetzer widerspricht
    quotes = jyotish_book._lagna_quotes_about("Cancer", "Mars")
    assert any("I could not agree" in q["text"] for q in quotes)
