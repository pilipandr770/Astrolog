"""
Numerologie auf der Website. Die Zahlen rechnet und die Buchstellen wählt
app/services/numerology_book.py, Claude übersetzt und erklärt sie nur.

Der Name bleibt auf der Website und im Bericht: an das Sprachmodell gehen nur
die Zahlen und die Zitate.

present() baut aus Analyse und Modelltext das, was Seite und PDF zeigen.
"""
from datetime import date

from app.services import numerology_book
from app.web import horoscope, i18n

SERVICE = "numerology"
SCAN = "https://archive.org/details/in.ernet.dli.2015.70770"
FREE_QUOTES = 2     # so viele Zitate zur Geburtszahl sieht man ohne Zahlung


def check_input(form) -> dict:
    name = " ".join(form.get("name", "").split())
    try:
        numerology_book.split_name(name)
    except ValueError:
        raise horoscope.InputError("error_name")
    try:
        birth = date.fromisoformat(form.get("birth_date", "").strip())
    except ValueError:
        raise horoscope.InputError("error_birth_date")
    if not horoscope.EARLIEST_BIRTH <= birth <= date.today():
        raise horoscope.InputError("error_birth_date")
    return {"name": name, "birth_date": birth.isoformat()}


def analyze(reading: dict) -> dict:
    data = horoscope.data_of(reading)
    return numerology_book.analyze(data["name"], date.fromisoformat(data["birth_date"]))


def steps(total: int) -> str:
    """"18" wird zu "1 + 8 = 9"; eine Ziffer bleibt, wie sie ist."""
    parts = []
    while total > 9:
        digits = str(total)
        total = sum(int(d) for d in digits)
        parts.append(f"{' + '.join(digits)} = {total}")
    return ", ".join(parts) or str(total)


def _places(block: dict, calc: dict, lang: str, named: bool) -> str:
    """Wo im Namen die Zahl vorkommt — für das Modell ohne die Wörter selbst."""
    def label(place):
        if place == "full":
            return i18n.t(lang, "num_full_name")
        return calc["words"][place]["word"] if named else i18n.t(lang, "num_word_n").format(n=place + 1)

    return ", ".join(label(place) for place in block["places"])


def _facts(block: dict, calc: dict, lang: str, named: bool = True) -> list[str]:
    """Was der Code gerechnet hat, als Sätze."""
    t = lambda key: i18n.t(lang, key)                                        # noqa: E731
    kind = block["kind"]
    if kind == "birth":
        if not calc["period"]:
            return []
        start, end = (f"{day:02d}.{month:02d}." for month, day in calc["period"])
        return [t("num_fact_period").format(start=start, end=end)]
    if kind == "luck":
        return [t("num_fact_luck")]
    if kind == "name":
        return [t("num_fact_name_same")] if block["same"] else []
    if kind == "compound":
        lines = [t("num_fact_compound").format(places=_places(block, calc, lang, named))]
        if not block["quotes"]:
            lines.append(t("num_beyond"))
        elif block["source"] != block["number"]:
            lines.append(t("num_fact_same_as").format(number=block["number"], source=block["source"]))
        return lines
    if block["agree"]:
        return [t("num_fact_agree").format(number=calc["name_number"])]
    return [t("num_fact_disagree").format(birth=calc["birth_number"], name=calc["name_number"])]


def _heading(block: dict, lang: str) -> str:
    return i18n.t(lang, f"num_{block['kind']}_heading").format(number=block.get("number"))


def _reference(quote: dict, lang: str) -> str:
    return i18n.t(lang, "ref_numbers").format(pages="–".join(str(p) for p in quote["pages"]))


def _for_model(block: dict, calc: dict, lang: str, quotes: list | None = None) -> dict:
    """Angaben und Fundstellen in der Sprache des Berichts: so übernimmt das Modell die richtigen Wörter."""
    facts = " ".join([_heading(block, lang) + "."] + _facts(block, calc, lang, named=False))
    return {
        "id": block["id"], "facts": facts,
        "quotes": [{"source": _reference(q, lang), "text": q["text"]} for q in (quotes or block["quotes"])],
    }


def teaser(reading: dict, language: str) -> str:
    from app.services import claude_service

    analysis = analyze(reading)
    birth = analysis["blocks"][0]
    return claude_service.generate_numerology_teaser(
        {"language": language},
        _for_model(birth, analysis["calc"], reading["lang"], birth["quotes"][:FREE_QUOTES]),
    )


def make_report(reading: dict, language: str, path: str) -> dict:
    from app.services import claude_service, pdf_generator

    analysis = analyze(reading)
    lang = reading["lang"]
    model = claude_service.generate_numerology_report(
        {"language": language},
        [_for_model(block, analysis["calc"], lang) for block in analysis["blocks"] if block["quotes"]],
    )
    result = {**analysis, "model": model}

    data = horoscope.data_of(reading)
    meta = {"date": horoscope.birth_day(data), "name": data["name"]}
    pdf_generator.generate_numerology_pdf(path, meta, present(result, lang), i18n.texts(lang))
    return result


def _paragraphs(text: str) -> list[str]:
    return [p.strip() for p in (text or "").split("\n") if p.strip()]


def present(result: dict, lang: str) -> dict:
    """Rechnung und Abschnitte in der Sprache der Seite; result mit "model" ist der bezahlte Bericht."""
    t = lambda key: i18n.t(lang, key)                                        # noqa: E731
    calc = result["calc"]
    model = result.get("model") or {}
    texts = model.get("texts", {})
    sections = []
    for block in result["blocks"]:
        sections.append({
            "id": block["id"], "kind": block["kind"], "heading": _heading(block, lang),
            "facts": _facts(block, calc, lang),
            "note": t("num_omitted_note") if block["omitted"] else "",
            "quotes": [{"ref": _reference(q, lang), "text": q["text"], "url": SCAN} for q in block["quotes"]],
            **texts.get(block["id"], {}),
        })

    words = [{**word, "steps": steps(word["total"])} for word in calc["words"]]
    full = ""
    if len(words) > 1:
        addends = " + ".join(str(word["single"]) for word in words)
        full = t("num_calc_full").format(steps=f"{addends} = {calc['compound']}"
                                         + (f", {steps(calc['compound'])}" if calc["compound"] > 9 else ""))
    compounds = [str(b["number"]) for b in result["blocks"] if b["kind"] == "compound" and b["quotes"]]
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
        "words": words,
        "birth_number": calc["birth_number"],
        "name_number": calc["name_number"],
        "calc_birth": t("num_calc_birth").format(day=calc["birth_day"], steps=steps(calc["birth_day"])),
        "calc_full": full,
        "compounds": ", ".join(compounds),
        "overview": overview,
        "themes": [
            {"id": theme["id"], "heading": t(f"theme_{theme['id']}"), "paragraphs": _paragraphs(theme["text"]),
             "sources": " · ".join(headings[s] for s in theme["sources"] if s in headings)}
            for theme in model.get("themes", [])
        ],
        "lucky": _paragraphs(model.get("lucky", "")),
        # nur ältere Berichte
        "summary": _paragraphs(model.get("summary", "")),
        "key_points": model.get("key_points", []),
    }


def alphabet() -> list[tuple[int, list[str]]]:
    """Die Tabelle des Buchs, nach Werten geordnet."""
    letters = numerology_book.data()["letters"]
    return [(value, [c for c, v in letters.items() if v == value]) for value in sorted(set(letters.values()))]
