"""
Рендер PDF-отчёта. WeasyPrint конвертирует HTML+CSS в PDF — проще всего
делать красивую вёрстку, дизайн полностью через CSS в шаблоне
(report_base.html + report.html / jyotish_report.html).

Тело отчёта (интерпретация) приходит от Claude в Markdown и конвертируется
здесь в HTML — Claude пишет ВЕСЬ текст (заголовки, таблицу позиций,
секцию про календарь) на языке клиента, поэтому в шаблоне почти нет
статических надписей (см. обсуждение "смесь трёх языков" в чате).
Графика (карта-кундли, шкала Даш) — языконезависимая, см. chart_svg.py.

Первый заголовок "# ..." из текста Claude уходит на обложку
(split_title); остальное — тело отчёта.
"""
import io
import logging
import os
import re
from datetime import date

import markdown
from jinja2 import Environment, FileSystemLoader
from markupsafe import Markup
from pypdf import PdfReader, PdfWriter
from weasyprint import HTML

from app.services import chart_svg, tarot
from app.web import i18n

TEMPLATE_DIR = os.path.join(os.path.dirname(__file__), "..", "templates")
# PDF-Stichwort eines Berichts, dessen Deckblatt in der Geschenk-Ausgabe entfallen darf
COVER_OPTIONAL = "cover-optional"
# fontTools meldet jede Schrift-Tabelle auf INFO — echte Fehler gingen darin unter
logging.getLogger("fontTools").setLevel(logging.WARNING)

env = Environment(loader=FileSystemLoader(TEMPLATE_DIR), autoescape=True)

# Языконезависимые символы для ячеек календарной сетки; их расшифровка
# стоит в таблице позиций, которую пишет Claude (колонка с теми же
# символами, см. claude_service — positions_text).
PLANET_ABBR = chart_svg.PLANET_GLYPHS

_TITLE_RE = re.compile(r"^\s*#\s+(.+?)\s*#*\s*$", re.MULTILINE)


def split_title(markdown_text: str) -> tuple[str, str]:
    """
    Отделяет первый H1 ("# Заголовок") — он печатается на обложке.
    Возвращает (title, остальной markdown). Без H1 — ("", текст без изменений).
    """
    match = _TITLE_RE.search(markdown_text or "")
    if not match:
        return "", markdown_text or ""
    title = match.group(1).strip()
    rest = (markdown_text[: match.start()] + markdown_text[match.end():]).strip()
    return title, rest


def language_of(text: str) -> str:
    """Sprache eines fertigen Berichts, grob an den Zeichen erkannt — reicht
    für die wenigen festen Zeilen (der Bot kennt keinen Sprachcode)."""
    text = (text or "").lower()
    letters = [c for c in text if c.isalpha()]
    if sum("\u0400" <= c <= "\u04ff" for c in letters) > len(letters) / 2:
        return "uk" if sum(c in "іїєґ" for c in text) > sum(c in "ыэъё" for c in text) else "ru"
    words = re.findall(r"[^\W\d_]+", text)
    hits = [w for w in words if w in ("der", "die", "und", "ist", "das", "du", "nicht", "mit")]
    english = sum(w in ("the", "and", "is", "of", "you", "your") for w in words)
    # Andere Sprachen (die Felix-API kennt auch Polnisch, Französisch …) bekommen
    # Englisch; ein einzelnes "du" im Französischen macht noch kein Deutsch
    return "de" if len(set(hits)) >= 2 and len(hits) > english else "en"


def _paragraphs(text: str) -> list[str]:
    return [p.strip() for p in (text or "").split("\n") if p.strip()]


def _render_markdown(text: str) -> str:
    return markdown.markdown(text, extensions=["tables", "sane_lists"])


def insert_after_first_table(html: str, fragment: str) -> str:
    """
    Вставляет графику сразу после таблицы позиций (первая таблица в тексте
    Claude) — там, где читатель только что увидел планеты. Без таблицы —
    в начало тела.
    """
    if not fragment:
        return html
    marker = "</table>"
    idx = html.find(marker)
    if idx == -1:
        return fragment + html
    idx += len(marker)
    return html[:idx] + fragment + html[idx:]


def _render(template_name: str, output_path: str, text: str, **context) -> str:
    """text — etwas vom Berichtstext, daran hängt die Sprache der festen Zeilen.
    Kennt der Aufrufer die Sprache, übergibt er die Zeilen selbst (fixed)."""
    template = env.get_template(template_name)
    context.setdefault("fixed", i18n.texts(language_of(text)))
    html_content = template.render(
        report_date=date.today().strftime("%d.%m.%Y"),
        stars_svg=Markup(chart_svg.starfield_svg()),
        **context,
    )
    HTML(string=html_content, base_url=TEMPLATE_DIR).write_pdf(output_path)
    return output_path


def generate_report_pdf(
    output_path: str,
    birth_data: dict,
    houses: dict,
    findings: list,
    interpretation_text: str,
    calendar: list | None = None,
):
    """
    findings остаются в сигнатуре для совместимости, но в шаблоне не
    отображаются напрямую: сырые правила были на английском и дублировали
    интерпретацию (см. ревью первого реального отчёта) — их содержимое
    доносит текст Claude. houses — для карты-кундли на обложке.
    """
    title, body = split_title(interpretation_text)
    return _render(
        "report.html",
        output_path,
        interpretation_text,
        method_label="Lal Kitab",
        title=title,
        birth_data=birth_data,
        chart_svg=Markup(chart_svg.north_indian_chart_svg(
            houses, line_color="#c9a24a", text_color="#f4ecdc", sign_color="#c9a24a",
            lagna_fill="rgba(201,162,74,0.10)",
        )) if houses else None,
        interpretation_html=Markup(_render_markdown(body)),
        calendar=calendar,
        planet_abbr=PLANET_ABBR,
        planet_colors=chart_svg.PLANET_COLORS,
    )


def generate_jyotish_report_pdf(
    output_path: str,
    birth_data: dict,
    interpretation_text: str,
    segments: list | None = None,
    houses: dict | None = None,
    mahadashas: list | None = None,
    antardashas: list | None = None,
    birth_date: date | None = None,
    today: date | None = None,
):
    """
    Jyotish-Pendant zu generate_report_pdf() — eigenes Template
    (jyotish_report.html) mit Dasha-Zeitstrahl (ganzes Leben + Antardashas
    der laufenden Mahadasha, direkt nach Claudes Positionstabelle) und dem
    30-Tage-Zeitplan (siehe app.services.dasha.compute_month_segments) am Ende.
    """
    title, body = split_title(interpretation_text)
    body_html = _render_markdown(body)

    if mahadashas and birth_date:
        timeline = chart_svg.dasha_timeline_svg(
            mahadashas, antardashas, today or date.today(), birth_date,
        )
        body_html = insert_after_first_table(
            body_html, f'<figure class="timeline">{timeline}</figure>'
        )

    return _render(
        "jyotish_report.html",
        output_path,
        interpretation_text,
        method_label="Jyotish · Vimshottari Dasha",
        title=title,
        birth_data=birth_data,
        chart_svg=Markup(chart_svg.north_indian_chart_svg(
            houses, line_color="#c9a24a", text_color="#f4ecdc", sign_color="#c9a24a",
            lagna_fill="rgba(201,162,74,0.10)",
        )) if houses else None,
        interpretation_html=Markup(body_html),
        segments=segments,
        planet_abbr=PLANET_ABBR,
        planet_colors=chart_svg.PLANET_COLORS,
    )


def generate_jyotish_book_pdf(
    output_path: str, birth_data: dict, houses: dict, book: dict, labels: dict, timeline: str, positions: list,
):
    """
    Jyotish-Bericht der Website: book aus app.web.jyotish.present() — vorn die
    Deutung nach Lebensbereichen, hinten Zitate, Übersetzung und Erklärung;
    labels sind die festen Texte der Sprache, positions die Zeilen der
    Planetentabelle (app.web.horoscope.view).
    """
    return _render(
        "jyotish_book_report.html",
        output_path,
        " ".join(p for theme in book["themes"] for p in theme["paragraphs"]),
        method_label="Jyotish · Vimshottari Dasha",
        title=book["title"],
        birth_data=birth_data,
        chart_svg=Markup(chart_svg.north_indian_chart_svg(
            houses, line_color="#9a7a3a", text_color="#2b2320", sign_color="#8a6a2a",
        )),
        wheel_svg=Markup(chart_svg.zodiac_wheel_svg()),
        positions=positions,
        book=book,
        labels=labels,
        fixed=labels,
        timeline=Markup(timeline),
    )


def generate_numerology_pdf(output_path: str, meta: dict, book: dict, labels: dict):
    """
    Zahlen-Bericht der Website: book aus app.web.numerology.present(); meta sind
    Name und Geburtsdatum, labels die festen Texte der Sprache.
    """
    return _render(
        "numerology_book_report.html",
        output_path,
        "",
        method_label="Cheiro's Book of Numbers",
        title=book["title"],
        birth_data=meta,
        chart_svg=None,
        book=book,
        labels=labels,
        fixed=labels,
    )


def generate_tarot_report_pdf(output_path: str, question: str, spread: list, reading: dict, about: str):
    """
    spread — aus app.services.tarot.spread() (Karte, Buchzitat, Bild);
    reading — aus claude_service.generate_tarot_reading(). Das Zitat kommt
    immer aus dem Buch, nie aus der Antwort des Modells.
    """
    today = date.today()
    return _render(
        "tarot_report.html",
        output_path,
        reading["summary"],
        method_label="Tarot · Waite-Smith",
        title=reading["title"],
        question=question,
        birth_data={"date": today.strftime("%d.%m.%Y")},
        cards=[{**card, "text": text} for card, text in zip(spread, reading["cards"])],
        chapters=tarot.CHAPTERS,
        labels=reading["labels"],
        summary=_paragraphs(reading["summary"]),
        overview=tarot.overview_parts(reading),
        about=about,
        source_line=tarot.SOURCE_LINE,
    )


def gift_pdf(report_path: str, lang: str, kind: str, name: str, occasion: str, greeting: str, sender: str) -> bytes:
    """
    Geschenk-Ausgabe: Deckblatt mit Namen und (falls vorhanden) eine Seite mit
    Glückwünschen, danach der fertige Bericht. Dessen eigenes Deckblatt entfällt,
    wenn er es als entbehrlich kennzeichnet (nichts darauf, was innen fehlt) —
    sonst lägen zwei Deckblätter hintereinander. Name und Gruß kommen vom
    Kunden — das Template maskiert sie (autoescape).
    """
    texts = i18n.texts(lang)
    cover = env.get_template("gift.html").render(
        stars_svg=Markup(chart_svg.starfield_svg()),
        wheel_svg=Markup(chart_svg.zodiac_wheel_svg()),
        occasion=texts[f"gift_cover_{occasion}"],
        kind=texts[f"gift_kind_{kind}"],
        next_line=texts["gift_next"],
        name=name,
        greeting=greeting,
        sender=sender,
        sender_line=texts["gift_cover_from"].format(sender=sender) if sender else "",
        today=date.today().strftime("%d.%m.%Y"),
    )
    writer = PdfWriter()
    writer.append(PdfReader(io.BytesIO(HTML(string=cover, base_url=TEMPLATE_DIR).write_pdf())))
    report = PdfReader(report_path)
    skip = 1 if COVER_OPTIONAL in str((report.metadata or {}).get("/Keywords", "")) else 0
    writer.append(report, pages=(skip, len(report.pages)))
    result = io.BytesIO()
    writer.write(result)
    return result.getvalue()
