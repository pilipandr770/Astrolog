"""
Jyotish-Horoskop auf der Website. Eingabe und Karte wie beim Lal-Kitab-
Horoskop (app/web/horoscope.py); die Buchstellen wählt
app/services/jyotish_book.py, Claude übersetzt und erklärt sie nur.

present() baut aus Analyse und Modelltext das, was Seite und PDF zeigen.
"""
from datetime import date

from markupsafe import Markup

from app.services import chart_svg, dasha, jyotish_book
from app.web import horoscope, i18n

SERVICE = horoscope.JYOTISH
SCANS = {
    "bj": "https://archive.org/details/b2488442x",
    "jc": "https://archive.org/details/jatakachundrika00unkngoog",
}


def analyze(reading: dict, today: date | None = None) -> dict:
    data = horoscope.data_of(reading)
    return jyotish_book.analyze(data["houses"], date.fromisoformat(data["birth_date"]), today or date.today())


def _day(iso: str) -> str:
    return date.fromisoformat(iso).strftime("%d.%m.%Y")


def _facts(block: dict, analysis: dict, lang: str) -> list[str]:
    """Was der Code über die Karte festgestellt hat, als Sätze."""
    t = lambda key: i18n.t(lang, key)                                        # noqa: E731
    sign = i18n.sign_name(jyotish_book.SIGNS.index(analysis["lagna"]), lang)
    if block["kind"] == "lagna":
        return [t("lagna_line").format(sign=sign)]
    if block["kind"] == "period":
        planet = i18n.planet_name(block["planet"], lang)
        return [
            t(f"period_{block['id']}_line").format(planet=planet, start=_day(block["start"]), end=_day(block["end"])),
            t(f"verdict_{block['verdict'] or 'none'}").format(planet=planet, sign=sign),
        ]
    if block["kind"] == "house":
        lines = [t("house_line").format(
            planet=i18n.planet_name(block["planet"], lang), house=block["house"],
            sign=i18n.sign_name(block["sign_index"], lang),
        )]
        if block["dignity"]:
            lines.append(t(f"dignity_{block['dignity']}"))
        return lines
    if block["kind"] == "strength":
        marked = [
            f"{i18n.planet_name(b['planet'], lang)}: {t('dignity_' + b['dignity']).lower()}"
            for b in analysis["blocks"] if b["kind"] == "house" and b["dignity"]
        ]
        return ["; ".join(marked) if marked else t("strength_none")]
    return []


def _for_model(block: dict, analysis: dict, lang: str) -> dict:
    """Angaben und Fundstellen in der Sprache des Berichts: so übernimmt das Modell die richtigen Wörter."""
    facts = " ".join(_facts(block, analysis, lang)) or "Allgemeine Regeln der Bücher."
    if block["kind"] == "period":
        # Ohne das heutige Datum hält das Modell eine laufende Periode leicht für künftig
        facts += f" (Heute ist der {_day(analysis['today'])}, diese Periode läuft bereits.)"
    return {
        "id": block["id"], "facts": facts,
        "quotes": [{"source": _reference(q, lang), "text": q["text"]} for q in block["quotes"]],
    }


def _request(language: str, style: str | None) -> dict:
    """Sprache und (nur aus dem Bot) der gewählte Ton."""
    return {"language": language, **({"style": style} if style else {})}


def teaser(reading: dict, language: str) -> str:
    from app.services import claude_service

    analysis = analyze(reading)
    blocks = [_for_model(b, analysis, reading["lang"]) for b in analysis["blocks"] if b["id"] in ("lagna", "maha", "antar")]
    return claude_service.generate_jyotish_book_teaser({"language": language}, blocks)


def chat_teaser(reading: dict, language: str, style: str | None = None) -> str:
    """Kostprobe im Bot: ohne Fachwörter. Sonne und Mond sagen am meisten über die Person."""
    from app.services import claude_service

    analysis = analyze(reading)
    blocks = [_for_model(b, analysis, reading["lang"]) for b in analysis["blocks"]
              if b["id"] in ("Sun", "Moon", "maha", "antar") and b["quotes"]]
    return claude_service.generate_jyotish_warm_teaser(_request(language, style), blocks)


def make_report(reading: dict, language: str, path: str, style: str | None = None) -> dict:
    from app.services import claude_service, pdf_generator, report_generator

    analysis = analyze(reading)
    model = claude_service.generate_jyotish_book_report(
        _request(language, style),
        [_for_model(block, analysis, reading["lang"]) for block in analysis["blocks"] if block["quotes"]],
    )
    result = {**analysis, "model": model}

    data = horoscope.data_of(reading)
    lang = reading["lang"]
    unknown = data["birth_time"] == "unbekannt"
    meta = {
        "date": horoscope.birth_day(data), "time": "" if unknown else data["birth_time"],
        "place": report_generator._short_place(data["birth_place"]),
    }
    pdf_generator.generate_jyotish_book_pdf(
        path, meta, data["houses"], present(result, lang), i18n.texts(lang),
        timeline(reading, analysis["today"], i18n.t(lang, "you_are_here")), horoscope.view(reading, lang)["rows"],
    )
    return result


def timeline(reading: dict, today: str, marker: str = "") -> Markup:
    """Zeitstrahl der Perioden: nur Symbole und Jahreszahlen, sprachfrei."""
    data = horoscope.data_of(reading)
    birth = date.fromisoformat(data["birth_date"])
    moon = data["houses"]["Moon"]["longitude"]
    now = date.fromisoformat(today)
    maha = dasha.compute_current_dasha(moon, birth, now)["mahadasha"]
    return Markup(chart_svg.dasha_timeline_svg(
        dasha.compute_mahadasha_sequence(moon, birth), dasha.compute_antardasha_sequence(maha), now, birth,
        marker=marker,
    ))


def _reference(quote: dict, lang: str) -> str:
    pages = "–".join(str(p) for p in quote["pages"])
    key = f"ref_{quote['book']}" + ("_note" if quote["note"] else "")
    return i18n.t(lang, key).format(number=quote["number"], pages=pages)


def _paragraphs(text: str) -> list[str]:
    return [p.strip() for p in (text or "").split("\n") if p.strip()]


def present(result: dict, lang: str) -> dict:
    """Abschnitte in der Sprache der Seite; result mit "model" ist der bezahlte Bericht."""
    t = lambda key: i18n.t(lang, key)                                        # noqa: E731
    model = result.get("model") or {}
    texts = model.get("texts", {})
    sections = []
    for block in result["blocks"]:
        facts = _facts(block, result, lang)
        heading = {
            "lagna": lambda: t("lagna_heading"),
            "period": lambda: t(f"{block['id']}_heading"),
            "rules": lambda: t("rules_heading"),
            "strength": lambda: t("strength_heading"),
            "house": lambda: facts.pop(0),
        }[block["kind"]]()
        note = ""
        if block.get("omitted"):
            note = t("omitted_note") if block["quotes"] else t("omitted_all")
        sections.append({
            "id": block["id"], "kind": block["kind"], "heading": heading, "facts": facts, "note": note,
            "quotes": [{"ref": _reference(q, lang), "text": q["text"], "url": SCANS[q["book"]]}
                       for q in block["quotes"]],
            **texts.get(block["id"], {}),
        })
    antardashas = [
        {"planet": i18n.planet_name(part["planet"], lang), "start": _day(part["start"]), "end": _day(part["end"]),
         "mark": t(f"mark_{part['verdict'] or 'none'}"), "current": part["current"]}
        for part in result["antardashas"]
    ]
    upcoming = result["next_maha"]
    headings = {section["id"]: section["heading"] for section in sections}
    overview = model.get("overview") or ""
    if isinstance(overview, dict):
        overview = [{"heading": t(f"overview_{part}"), "paragraphs": _paragraphs(overview[part])}
                    for part in ("strengths", "attention", "try") if overview.get(part)]
    else:       # Berichte von vor der Gliederung nach Lebensbereichen
        overview = [{"heading": "", "paragraphs": _paragraphs(overview)}] if overview else []
    return {
        "title": model.get("title", ""),
        "sections": sections,
        "antardashas": antardashas,
        "next_maha": t("next_maha").format(
            planet=i18n.planet_name(upcoming["planet"], lang), date=_day(upcoming["start"])) if upcoming else "",
        "names": t("names_legend").format(list=", ".join(
            f"{original} — {i18n.planet_name(english, lang)}"
            for original, english in jyotish_book.period_data()["names"].items()
            if original != i18n.planet_name(english, lang)
        )),
        "overview": overview,
        "themes": [
            {"id": theme["id"], "heading": t(f"theme_{theme['id']}"), "paragraphs": _paragraphs(theme["text"]),
             "sources": " · ".join(headings[s] for s in theme["sources"] if s in headings)}
            for theme in model.get("themes", [])
        ],
        "now": _paragraphs(model.get("now", "")),
        "periods": [line for s in sections if s["id"] in ("maha", "antar") for line in s["facts"][:1]],
        "summary": _paragraphs(model.get("summary", "")),
        "key_points": model.get("key_points", []),
        "as_of": t("as_of").format(date=_day(result["today"])),
    }
