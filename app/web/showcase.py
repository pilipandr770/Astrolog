"""Die Bilder im Karussell der Startseite, aus denselben Daten wie die Dienste."""
from math import cos, radians, sin

from app.services import chart_svg, dasha, numerology_book
from app.web import horoscope

# Beispielkarte: Planet -> Haus (nur Schmuck, keine Berechnung; je Haus höchstens einer,
# damit die großen Zeichen nicht übereinander liegen)
_SAMPLE = {"Sun": 1, "Mercury": 2, "Moon": 4, "Mars": 3, "Jupiter": 9, "Venus": 11, "Saturn": 7,
           "Rahu": 6, "Ketu": 12}
# Cheiro ist der Name, unter dem das Numerologie-Buch erschien
_WORD = "CHEIRO"


def _point(share: float, radius: float) -> tuple[float, float]:
    angle = radians(share * 360 - 90)
    return round(150 + radius * cos(angle), 1), round(150 + radius * sin(angle), 1)


def dasha_ring() -> list[dict]:
    """Die neun Perioden der Vimshottari Dasha als Bögen eines Kreises von 120 Jahren."""
    ring, start = [], 0
    for lord in dasha.DASHA_ORDER:
        years = dasha.DASHA_YEARS[lord]
        middle = (start + years / 2) / dasha.TOTAL_CYCLE_YEARS
        ring.append({"glyph": chart_svg.PLANET_GLYPHS[lord], "years": years, "start": start,
                     "glyph_at": _point(middle, 134), "years_at": _point(middle, 102)})
        start += years
    return ring


def art() -> dict:
    houses = {name: {"house": house, "sign_index": house - 1} for name, house in _SAMPLE.items()}
    word = [(letter, numerology_book.data()["letters"][letter]) for letter in _WORD]
    total = sum(value for _, value in word)
    return {"chart": horoscope.drawing(houses), "ring": dasha_ring(), "word": word, "total": total,
            "number": numerology_book.reduce(total)}
