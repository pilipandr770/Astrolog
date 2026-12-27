import io
import sys
import os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from datetime import date

import pytest
from pypdf import PdfReader

from app.services import pdf_generator


def _fake_calendar(days=3):
    calendar = []
    severities = ["positive", "caution", "mixed", "neutral"]
    for day_offset in range(days):
        blocks = []
        for block_index in range(12):
            blocks.append({
                "start_hour": block_index * 2,
                "end_hour": block_index * 2 + 2,
                "lagna_house": (block_index % 12) + 1,
                "content": {
                    "source": "transit" if block_index == 3 else "natal",
                    "planet": "Jupiter",
                    "rule": {"summary": "x", "severity": severities[block_index % 4]},
                } if block_index != 5 else None,  # ein leerer Block pro Tag
            })
        calendar.append({
            "date": date(2026, 7, 10 + day_offset),
            "slow_transits": {},
            "blocks": blocks,
        })
    return calendar


MARKDOWN_TEXT = """# Твоя карта

| Планета | Знак | Дом |
|---|---|---|
| Юпитер | Рыбы | 1 |

## Раздел

Немного **жирного** текста и *курсива*.

---

Список:
- раз
- два
"""


def test_generate_report_pdf_renders_markdown_and_calendar(tmp_path):
    output = str(tmp_path / "report.pdf")
    result = pdf_generator.generate_report_pdf(
        output,
        {"date": "15.05.1990", "time": "14:30", "place": "Berlin, Deutschland"},
        {"Moon": {"sign": "Cancer", "house": 4}},
        [],
        MARKDOWN_TEXT,
        calendar=_fake_calendar(),
    )
    assert os.path.exists(result)
    assert os.path.getsize(result) > 1000  # echtes PDF, kein leeres Artefakt


def test_generate_report_pdf_without_calendar(tmp_path):
    output = str(tmp_path / "report_no_cal.pdf")
    pdf_generator.generate_report_pdf(
        output,
        {"date": "15.05.1990", "time": "14:30", "place": "Berlin"},
        {},
        [],
        "## Nur Text\n\nOhne Kalender.",
    )
    assert os.path.getsize(output) > 500


def _fake_segments():
    return [
        {"start_date": date(2026, 7, 5), "end_date": date(2026, 7, 20), "mahadasha_lord": "Sun", "antardasha_lord": "Moon"},
        {"start_date": date(2026, 7, 20), "end_date": date(2026, 8, 4), "mahadasha_lord": "Sun", "antardasha_lord": "Mars"},
    ]


def test_generate_jyotish_report_pdf_renders_markdown_and_segments(tmp_path):
    output = str(tmp_path / "jyotish_report.pdf")
    result = pdf_generator.generate_jyotish_report_pdf(
        output,
        {"date": "15.05.1990", "time": "14:30", "place": "Berlin, Deutschland"},
        MARKDOWN_TEXT,
        segments=_fake_segments(),
    )
    assert os.path.exists(result)
    assert os.path.getsize(result) > 1000


def test_generate_jyotish_report_pdf_without_segments(tmp_path):
    output = str(tmp_path / "jyotish_report_no_seg.pdf")
    pdf_generator.generate_jyotish_report_pdf(
        output,
        {"date": "15.05.1990", "time": "14:30", "place": "Berlin"},
        "## Nur Text\n\nOhne Zeitplan.",
    )
    assert os.path.getsize(output) > 500


def test_split_title_moves_first_h1_to_cover():
    title, rest = pdf_generator.split_title(MARKDOWN_TEXT)
    assert title == "Твоя карта"
    assert not rest.startswith("#")
    assert "## Раздел" in rest


def test_split_title_without_h1():
    assert pdf_generator.split_title("## Nur H2\n\nText") == ("", "## Nur H2\n\nText")


def test_insert_after_first_table():
    html = "<p>a</p><table><tr><td>1</td></tr></table><p>b</p><table></table>"
    result = pdf_generator.insert_after_first_table(html, "<figure>X</figure>")
    assert result == "<p>a</p><table><tr><td>1</td></tr></table><figure>X</figure><p>b</p><table></table>"
    assert pdf_generator.insert_after_first_table("<p>a</p>", "<i/>") == "<i/><p>a</p>"


def test_generate_jyotish_report_pdf_with_chart_and_timeline(tmp_path):
    from app.services import dasha

    birth = date(1995, 5, 7)
    today = date(2026, 7, 12)
    current = dasha.compute_current_dasha(120.0, birth, today)["mahadasha"]
    output = str(tmp_path / "jyotish_full.pdf")
    pdf_generator.generate_jyotish_report_pdf(
        output,
        {"date": "07.05.1995", "time": "14:30", "place": "Kyiv, Україна"},
        MARKDOWN_TEXT,
        segments=_fake_segments(),
        houses={"Sun": {"sign_index": 0, "degree": 23.4, "house": 12}},
        mahadashas=dasha.compute_mahadasha_sequence(120.0, birth),
        antardashas=dasha.compute_antardasha_sequence(current),
        birth_date=birth,
        today=today,
    )
    assert os.path.getsize(output) > 1000


def test_jyotish_book_report_and_its_gift_edition(tmp_path, monkeypatch):
    """Ganzer Weg mit echtem WeasyPrint; im Geschenk entfällt das zweite Deckblatt."""
    import json

    from app.services import claude_service
    from app.web import jyotish

    def report(birth_data, blocks):
        return {
            "title": "Ваша карта",
            "overview": {"strengths": "Сила.", "attention": "Внимание.", "try": "Попробуйте."},
            "themes": [{"id": "work", "text": "Про дело.\n\nЕщё абзац.", "sources": ["Sun", "Moon"]}],
            "now": "Сейчас.",
            "texts": {b["id"]: {"translation": "Перевод.\nВторой.", "for_you": "Пояснение."} for b in blocks},
        }

    monkeypatch.setattr(claude_service, "generate_jyotish_book_report", report)
    signs = {"Sun": 0, "Moon": 1, "Mars": 2, "Mercury": 3, "Jupiter": 4, "Venus": 5, "Saturn": 6,
             "Rahu": 7, "Ketu": 1}
    houses = {name: {"sign_index": sign, "degree": 10.0, "longitude": sign * 30 + 10.0, "house": sign + 1}
              for name, sign in signs.items()}
    reading = {"lang": "ru", "data": json.dumps({
        "houses": houses, "birth_date": "1985-03-12", "birth_time": "14:30", "birth_place": "Berlin"})}
    path = str(tmp_path / "jyotish.pdf")
    jyotish.make_report(reading, "Russisch", path)

    pages = PdfReader(path).pages
    text = "".join(page.extract_text() for page in pages)
    for expected in ("Про дело.", "Дело и признание", "Откуда это", "вы сейчас здесь", "Периоды вашей жизни"):
        assert expected in text
    gift = PdfReader(io.BytesIO(pdf_generator.gift_pdf(path, "ru", "jyotish", "Оля", "self", "", "")))
    assert len(gift.pages) == len(pages)        # ein Deckblatt dazu, eines weg
    assert "Главное" in gift.pages[1].extract_text()


@pytest.mark.parametrize("greeting, extra_pages", [("С днём рождения!\nПусть всё получится.", 2), ("", 1)])
def test_gift_puts_cover_and_greeting_before_the_report(tmp_path, greeting, extra_pages):
    report = str(tmp_path / "report.pdf")
    pdf_generator.generate_report_pdf(
        report, {"date": "15.05.1990", "time": "14:30", "place": "Berlin"}, {}, [], MARKDOWN_TEXT,
    )
    content = pdf_generator.gift_pdf(report, "ru", "lalkitab", "<b>Оля</b>", "birthday", greeting, "Андрей")
    gift = PdfReader(io.BytesIO(content))
    assert len(gift.pages) == len(PdfReader(report).pages) + extra_pages
    cover = gift.pages[0].extract_text()
    assert "<b>" in cover and "рождения" in cover       # Kundeneingaben bleiben Text


@pytest.mark.parametrize("lang, language", [("ru", "Russisch"), ("de", "Deutsch")])
def test_numerology_report_and_its_gift_edition(tmp_path, monkeypatch, lang, language):
    """Ganzer Weg mit echtem WeasyPrint; im Geschenk entfällt das zweite Deckblatt."""
    import json

    from app.services import claude_service
    from app.web import i18n, numerology

    def report(birth_data, blocks):
        return {
            "title": "Titel",
            "overview": {"strengths": "Stärke.", "attention": "Achtung.", "try": "Versuch."},
            "themes": [{"id": "work", "text": "Arbeit warm.", "sources": ["birth"]}],
            "lucky": "Montag.",
            "texts": {b["id"]: {"translation": "Wortlaut.\nZweiter.", "for_you": "Erklärt."} for b in blocks},
        }

    monkeypatch.setattr(claude_service, "generate_numerology_report", report)
    reading = {"lang": lang, "data": json.dumps({"name": "Anna Berg", "birth_date": "1990-05-15"})}
    path = str(tmp_path / "numbers.pdf")
    numerology.make_report(reading, language, path)

    pages = PdfReader(path).pages
    text = "".join(page.extract_text() for page in pages)
    for expected in ("Arbeit warm.", "Montag.", "Wortlaut.", i18n.t(lang, "theme_work")):
        assert expected in text
    gift = PdfReader(io.BytesIO(pdf_generator.gift_pdf(path, lang, "numerology", "Оля", "self", "", "")))
    assert len(gift.pages) == len(pages)        # ein Deckblatt dazu, eines weg
    assert i18n.t(lang, "overview_title") in gift.pages[1].extract_text()


def test_tarot_report_and_its_gift_edition(tmp_path):
    from app.services import claude_service, tarot

    spread = tarot.spread([[card_id, i % 2 == 1] for i, card_id in enumerate(tarot.card_ids()[:10])])
    reading = {
        "title": "Ваш расклад", "labels": {key: f"Метка {key}" for key in claude_service._LABELS},
        "overview": {"strengths": "Сила.", "attention": "Внимание.", "try": "Попробуйте."},
        "cards": [{"position_name": f"Место {c['number']}", "position_meaning": "Смысл.", "card_name": "Карта",
                   "front": "Тёплый текст. " * 20, "translation": "Перевод.\nВторой.", "for_you": "Пояснение. " * 12}
                  for c in spread],
        "summary": "Итог.\nЕщё.",
    }
    path = str(tmp_path / "tarot.pdf")
    pdf_generator.generate_tarot_report_pdf(path, "Что с работой?", spread, reading, "О книге.")

    pages = PdfReader(path).pages
    text = "".join(page.extract_text() for page in pages)
    for expected in ("Сила.", "Метка spread", "Метка outcome", "Тёплый текст.", "Перевод.", "кельтский крест"):
        assert expected in text
    gift = PdfReader(io.BytesIO(pdf_generator.gift_pdf(path, "ru", "tarot", "Оля", "self", "", "")))
    assert len(gift.pages) == len(pages)
    assert "Сила." in gift.pages[1].extract_text()
    # Kreuz und Legende passen auf eine Seite
    assert "кельтский крест" in pages[2].extract_text() and "Место 10" in pages[2].extract_text()
