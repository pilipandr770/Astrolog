"""Auswahl der Buchstellen zu einer Karte (app/services/jyotish_book.py)."""
import json
import os
import re
import sys
from datetime import date

import pytest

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


def _model(monkeypatch, texts, *fronts):
    """Antworten in der Reihenfolge der Aufrufe: erst die Buchtexte, dann der vordere Teil."""
    from types import SimpleNamespace

    from app.services import claude_service

    asked = []
    answers = [texts, *fronts]

    def create(**kwargs):
        asked.append(kwargs)
        answer = answers[len(asked) - 1]
        return SimpleNamespace(content=[SimpleNamespace(type="tool_use", input=answer)], stop_reason="tool_use")

    monkeypatch.setattr(claude_service, "client", SimpleNamespace(messages=SimpleNamespace(create=create)))
    monkeypatch.setattr(claude_service, "_with_extra_instructions", lambda system: system)
    return claude_service, asked


BLOCKS = [{"id": name, "facts": "F", "quotes": [{"source": "S", "text": "T"}]} for name in ("lagna", "Sun")]
TEXTS = {"sections": [{"id": b["id"], "translation": f"Stelle {b['id']}", "for_you": "F"} for b in BLOCKS]}
FRONT = {
    "title": "Titel",
    "overview": {"strengths": "S", "attention": "A", "try": "T"},
    "themes": [{"id": "money", "text": "Geld", "sources": ["Sun", "erfunden"]},
               {"id": "character", "text": "Wesen", "sources": []}],
    "now": "Jetzt",
}


def test_report_is_ordered_by_area_of_life(monkeypatch):
    claude_service, asked = _model(monkeypatch, TEXTS, FRONT)
    result = claude_service.generate_jyotish_book_report({"language": "Russisch"}, BLOCKS)
    assert [t["id"] for t in result["themes"]] == ["character", "money"]     # feste Reihenfolge
    assert result["themes"][1]["sources"] == ["Sun"]                          # Erfundenes fällt weg
    assert set(result["texts"]) == {"lagna", "Sun"} and len(asked) == 2
    # Der vordere Teil entsteht aus den Übersetzungen, ohne die Regeln zum Zitieren
    front = asked[1]
    assert "Stelle Sun" in front["messages"][0]["content"] and "Fundstelle" not in front["system"]
    for call in asked:
        schema = call["tools"][0]["input_schema"]
        assert call["tools"][0]["strict"] and set(schema["required"]) == set(schema["properties"])


def test_front_that_names_planets_is_asked_again(monkeypatch):
    leaking = {**FRONT, "now": "Юпитер в 11-м доме, как пишет книга."}
    claude_service, asked = _model(monkeypatch, TEXTS, leaking, FRONT)
    result = claude_service.generate_jyotish_book_report({"language": "Russisch"}, BLOCKS)
    assert result["now"] == "Jetzt" and len(asked) == 3
    assert "Юпитер" in asked[2]["messages"][0]["content"]


def test_informal_address_in_the_appendix_is_repaired(monkeypatch):
    from types import SimpleNamespace

    informal = {"sections": [TEXTS["sections"][0] | {"for_you": "Для твоего знака это важно."},
                             TEXTS["sections"][1]]}
    fixed = {"texts": [{"id": "lagna", "text": "Для вашего знака это важно."},
                       {"id": "Sun", "text": "nicht verlangt"}]}
    claude_service, asked = _model(monkeypatch, informal, fixed, FRONT)
    result = claude_service.generate_jyotish_book_report({"language": "Russisch"}, BLOCKS)
    assert result["texts"]["lagna"]["for_you"] == "Для вашего знака это важно."
    assert result["texts"]["Sun"]["for_you"] == "F" and len(asked) == 3
    assert not claude_service._INFORMAL.search("Ваш путь, ваши стихи и цветы, отвод, старт, тип.")


def test_everyday_words_are_no_leak():
    from app.services import claude_service

    fine = "Без страха и спешки: ваш дом, семья, получать радость, марш вперёд, місяць спокою."
    assert not claude_service._FRONT_LEAKS.search(fine)
    for word in ("Марс", "Раху", "Солнце", "по словам книги", "in the 7th house", "im 7. Haus", "сексуальной"):
        assert claude_service._FRONT_LEAKS.search(word), word


@pytest.mark.parametrize("texts, front", [
    ({"sections": TEXTS["sections"][:1]}, FRONT),
    (TEXTS, {k: v for k, v in FRONT.items() if k != "title"}),
    (TEXTS, {k: v for k, v in FRONT.items() if k != "themes"}),
    (TEXTS, {**FRONT, "overview": {"strengths": "S"}}),
])
def test_incomplete_report_is_rejected(monkeypatch, texts, front):
    claude_service, _ = _model(monkeypatch, texts, front, front)     # vorn zweimal dasselbe
    with pytest.raises(ValueError):
        claude_service.generate_jyotish_book_report({"language": "Russisch"}, BLOCKS)


def test_disputed_planet_carries_the_translators_objection():
    # Krebs: das Buch nennt Mars gut und schlecht, der Übersetzer widerspricht
    quotes = jyotish_book._lagna_quotes_about("Cancer", "Mars")
    assert any("I could not agree" in q["text"] for q in quotes)


def test_gendered_first_person_is_rejected_but_neutral_wording_is_not():
    from app.services import claude_service

    for text in ("всё ли, что я сделал сегодня", "що я зробив", "я не заметила"):
        assert claude_service._leaks_in([text]), text
    for text in ("что было сделано сегодня", "Вы сделали многое", "моя семья была рядом"):
        assert not claude_service._leaks_in([text]), text


def test_chat_teaser_is_asked_again_when_it_names_a_planet(monkeypatch):
    from app.services import claude_service

    answers = iter(["Ваш Юпитер силён.", "Вы умеете идти к своему."])
    prompts = []

    def create(**kwargs):
        prompts.append(kwargs["messages"][0]["content"])
        block = type("Block", (), {"type": "text", "text": next(answers)})()
        return type("Response", (), {"content": [block]})()

    monkeypatch.setattr(claude_service.client.messages, "create", create)
    monkeypatch.setattr(claude_service.settings, "get_setting", lambda *a, **k: "")
    block = {"id": "Sun", "facts": "", "quotes": [{"source": "s", "text": "t"}]}
    assert claude_service.generate_jyotish_warm_teaser({"language": "Russisch"}, [block]) == "Вы умеете идти к своему."
    assert "Юпитер" in prompts[1]


def test_front_drops_an_empty_area_and_is_asked_again_when_a_part_is_missing(monkeypatch):
    from app.services import claude_service

    full = {"title": "T", "now": "N", "overview": {"strengths": "a", "attention": "b", "try": "c"},
            "themes": [{"id": "work", "text": "w", "sources": []}, {"id": "money", "text": "", "sources": []}]}
    answers = iter([{**full, "now": ""}, full])

    def create(**kwargs):
        block = type("Block", (), {"type": "tool_use", "input": next(answers)})()
        return type("Response", (), {"content": [block], "stop_reason": "tool_use"})()

    monkeypatch.setattr(claude_service.client.messages, "create", create)
    monkeypatch.setattr(claude_service.settings, "get_setting", lambda *a, **k: "")
    front = claude_service._front(claude_service._FRONT_RULES, claude_service.JYOTISH_FRONT_TOOL,
                                  claude_service._jyotish_front_check, lambda front: [], {}, "Abschnitt Sun")
    assert front["now"] == "N"
    assert [theme["id"] for theme in front["themes"]] == ["work"]
