"""
SVG-Grafiken für den PDF-Bericht (von WeasyPrint inline gerendert).

Bewusst SPRACHNEUTRAL: nur Planetensymbole (☉ ☽ ♂ …), Zahlen und Daten —
keine Wörter. Den Text schreibt Claude in der Sprache des Kunden (siehe
pdf_generator-Docstring, "Sprachmix"-Diskussion); die Symbol-Legende steht
in Claudes Positionstabelle (Spalte mit denselben Symbolen, siehe
claude_service.PLANET_GLYPHS).

- north_indian_chart_svg(): klassische nordindische Rautenkarte (Kundli) —
  Häuser fest, Zeichen als Zahl 1-12, Planeten mit Grad, Lagna (Haus 1)
  dezent hervorgehoben.
- dasha_timeline_svg(): Lebens-Zeitstrahl der Vimshottari-Mahadashas plus
  die Antardashas der laufenden Mahadasha, jeweils mit "Heute"-Marker.

Die Symbole brauchen eine Schrift mit dem Unicode-Block "Miscellaneous
Symbols" — im Docker-Image ist dafür fonts-dejavu-core installiert.
"""
import math
from datetime import date
from html import escape

PLANET_GLYPHS = {
    "Sun": "☉",
    "Moon": "☽",
    "Mars": "♂",
    "Mercury": "☿",
    "Jupiter": "♃",
    "Venus": "♀",
    "Saturn": "♄",
    "Rahu": "☊",
    "Ketu": "☋",
}

PLANET_COLORS = {
    "Sun": "#d9822b",
    "Moon": "#8fa7c4",
    "Mars": "#b8423a",
    "Mercury": "#3f8f5e",
    "Jupiter": "#d6a531",
    "Venus": "#c97fa6",
    "Saturn": "#4b4f8c",
    "Rahu": "#6d5a4a",
    "Ketu": "#958777",
}

PLANET_ORDER = ["Sun", "Moon", "Mars", "Mercury", "Jupiter", "Venus", "Saturn", "Rahu", "Ketu"]

GLYPH_FONT = "DejaVu Sans, sans-serif"

# --- Nordindische Karte ---------------------------------------------------
# Koordinaten für eine 400x400-Karte. Haus 1 = obere Raute, dann gegen den
# Uhrzeigersinn (Standardlayout des North-Indian-Chart).
_S = 400
# (Mittelpunkt für Planeten, Position der Zeichenzahl, Form)
#   Form "diamond" = große Raute (Kendra-Häuser 1/4/7/10),
#   "tri_h" = flaches Dreieck oben/unten, "tri_v" = schmales Dreieck links/rechts.
_HOUSE_LAYOUT = {
    1: ((200, 100), (200, 182), "diamond"),
    2: ((100, 38), (100, 84), "tri_h"),
    3: ((36, 100), (84, 100), "tri_v"),
    4: ((100, 200), (182, 200), "diamond"),
    5: ((36, 300), (84, 300), "tri_v"),
    6: ((100, 362), (100, 318), "tri_h"),
    7: ((200, 300), (200, 220), "diamond"),
    8: ((300, 362), (300, 318), "tri_h"),
    9: ((364, 300), (316, 300), "tri_v"),
    10: ((300, 200), (218, 200), "diamond"),
    11: ((364, 100), (316, 100), "tri_v"),
    12: ((300, 38), (300, 84), "tri_h"),
}

# Raute von Haus 1 (Lagna) — wird dezent eingefärbt.
_LAGNA_POLYGON = "200,0 300,100 200,200 100,100"


def ascendant_sign_index(houses: dict) -> int | None:
    """
    Rekonstruiert den Lagna-Zeichenindex aus dem houses-Dict (das den
    Aszendenten selbst nicht enthält, siehe ephemeris.assign_houses):
    house = (sign_index - asc) % 12 + 1  =>  asc = (sign_index - house + 1) % 12.
    """
    for data in houses.values():
        if "sign_index" in data and "house" in data:
            return (data["sign_index"] - data["house"] + 1) % 12
    return None


def _planet_label(name: str, data: dict) -> str:
    glyph = PLANET_GLYPHS.get(name, name[:2])
    degree = data.get("degree")
    if degree is None:
        return glyph
    return f"{glyph} {int(degree)}°"


def _rows(labels: list[str], shape: str) -> list[list[str]]:
    if shape == "tri_h":
        per_row = 3
    elif shape == "diamond":
        per_row = 2 if len(labels) > 3 else 1
    else:
        per_row = 1
    return [labels[i:i + per_row] for i in range(0, len(labels), per_row)]


def north_indian_chart_svg(
    houses: dict,
    line_color: str = "#c9a24a",
    text_color: str = "#2b2320",
    sign_color: str = "#9a7a3a",
    lagna_fill: str = "rgba(201,162,74,0.16)",
    size_px: int = 400,
) -> str:
    """
    houses — {planet: {"house", "degree", "sign_index", ...}} wie aus
    ephemeris.assign_houses().
    """
    asc = ascendant_sign_index(houses)

    by_house: dict[int, list[str]] = {h: [] for h in range(1, 13)}
    for name in PLANET_ORDER:
        data = houses.get(name)
        if data and data.get("house") in by_house:
            by_house[data["house"]].append(_planet_label(name, data))

    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="-4 -4 {_S + 8} {_S + 8}" '
        f'width="{size_px}" height="{size_px}">'
    ]

    parts.append(f'<polygon points="{_LAGNA_POLYGON}" fill="{lagna_fill}" stroke="none"/>')

    stroke = f'stroke="{line_color}" stroke-width="2" fill="none"'
    parts += [
        f'<rect x="0" y="0" width="{_S}" height="{_S}" {stroke}/>',
        f'<line x1="0" y1="0" x2="{_S}" y2="{_S}" {stroke}/>',
        f'<line x1="{_S}" y1="0" x2="0" y2="{_S}" {stroke}/>',
        f'<polygon points="200,0 400,200 200,400 0,200" {stroke}/>',
    ]

    for house_no, ((cx, cy), (sx, sy), shape) in _HOUSE_LAYOUT.items():
        if asc is not None:
            sign_number = (asc + house_no - 1) % 12 + 1
            parts.append(
                f'<text x="{sx}" y="{sy}" font-family="{GLYPH_FONT}" font-size="12" '
                f'fill="{sign_color}" text-anchor="middle" dominant-baseline="central">{sign_number}</text>'
            )

        labels = by_house[house_no]
        if not labels:
            continue
        rows = _rows(labels, shape)
        font_size = 15 if shape == "diamond" else 13
        line_height = font_size + 4
        top = cy - (len(rows) - 1) * line_height / 2
        for row_index, row in enumerate(rows):
            y = top + row_index * line_height
            text = "  ".join(escape(label) for label in row)
            parts.append(
                f'<text x="{cx}" y="{y:.1f}" font-family="{GLYPH_FONT}" font-size="{font_size}" '
                f'fill="{text_color}" text-anchor="middle" dominant-baseline="central">{text}</text>'
            )

    parts.append("</svg>")
    return "".join(parts)


# --- Dasha-Zeitstrahl -----------------------------------------------------

def _fraction(on_date: date, start: date, end: date) -> float:
    total = (end - start).days or 1
    return min(1.0, max(0.0, (on_date - start).days / total))


def _timeline_bar(
    periods: list[dict],
    today: date,
    x0: float,
    y: float,
    width: float,
    height: float,
    label_fmt,
    current_lord: str | None,
) -> list[str]:
    start, end = periods[0]["start_date"], periods[-1]["end_date"]
    total_days = (end - start).days or 1
    parts = []
    for period in periods:
        px = x0 + width * (period["start_date"] - start).days / total_days
        pw = width * (period["end_date"] - period["start_date"]).days / total_days
        lord = period["lord"]
        is_current = lord == current_lord and period["start_date"] <= today < period["end_date"]
        opacity = "1" if is_current else "0.55"
        parts.append(
            f'<rect x="{px:.1f}" y="{y}" width="{max(pw - 1, 0.5):.1f}" height="{height}" '
            f'rx="3" fill="{PLANET_COLORS.get(lord, "#888")}" fill-opacity="{opacity}"/>'
        )
        if pw >= 18:
            parts.append(
                f'<text x="{px + pw / 2:.1f}" y="{y + height / 2:.1f}" font-family="{GLYPH_FONT}" '
                f'font-size="{14 if height >= 26 else 11}" fill="#ffffff" text-anchor="middle" '
                f'dominant-baseline="central">{PLANET_GLYPHS.get(lord, lord[:2])}</text>'
            )
        if pw >= 44:
            parts.append(
                f'<text x="{px + 1:.1f}" y="{y + height + 12:.1f}" font-family="{GLYPH_FONT}" '
                f'font-size="8.5" fill="#6f6458">{escape(label_fmt(period["start_date"]))}</text>'
            )

    if start <= today < end:
        tx = x0 + width * _fraction(today, start, end)
        parts.append(
            f'<line x1="{tx:.1f}" y1="{y - 7}" x2="{tx:.1f}" y2="{y + height + 3}" '
            f'stroke="#2b2320" stroke-width="1.6"/>'
        )
        parts.append(
            f'<polygon points="{tx - 5:.1f},{y - 13} {tx + 5:.1f},{y - 13} {tx:.1f},{y - 6}" fill="#2b2320"/>'
        )
    return parts


def dasha_timeline_svg(
    mahadashas: list[dict],
    antardashas: list[dict] | None,
    today: date,
    birth_date: date,
    max_age_years: int = 100,
    marker: str = "",
) -> str:
    """
    mahadashas — dasha.compute_mahadasha_sequence(); antardashas —
    dasha.compute_antardasha_sequence(<laufende Mahadasha>). Der Lebensstrahl
    wird bei max_age_years abgeschnitten (120-Jahres-Zyklus wäre unnötig lang).
    marker: Beschriftung der "Heute"-Marke in der Sprache des Berichts.
    """
    width, x0 = 640, 10
    horizon = date(birth_date.year + max_age_years, birth_date.month, min(birth_date.day, 28))
    life = []
    for period in mahadashas:
        if period["start_date"] >= horizon:
            break
        life.append({**period, "end_date": min(period["end_date"], horizon)})

    current_maha = next((p for p in life if p["start_date"] <= today < p["end_date"]), None)
    current_maha_lord = current_maha["lord"] if current_maha else None

    has_antar = bool(antardashas)
    height = 170 if has_antar else 72
    top = -14 if marker else 0
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 {top} {width + 2 * x0} {height - top}" '
        f'width="100%">'
    ]
    if marker and life[0]["start_date"] <= today < life[-1]["end_date"]:
        x = x0 + width * _fraction(today, life[0]["start_date"], life[-1]["end_date"])
        anchor = "start" if x < 80 else "end" if x > width - 80 else "middle"
        parts.append(
            f'<text x="{x:.1f}" y="-2" font-family="{GLYPH_FONT}" font-size="12" fill="#2b2320" '
            f'text-anchor="{anchor}">{escape(marker)}</text>'
        )
    parts += _timeline_bar(
        life, today, x0, 18, width, 30,
        lambda d: str(d.year), current_maha_lord,
    )

    if has_antar and current_maha:
        current_antar = next(
            (p["lord"] for p in antardashas if p["start_date"] <= today < p["end_date"]), None
        )
        # Verbindungslinien: aktuelle Mahadasha -> volle Breite der Antardasha-Leiste
        life_start, life_end = life[0]["start_date"], life[-1]["end_date"]
        total = (life_end - life_start).days or 1
        mx0 = x0 + width * (current_maha["start_date"] - life_start).days / total
        mx1 = x0 + width * (current_maha["end_date"] - life_start).days / total
        parts.append(
            f'<polygon points="{mx0:.1f},64 {mx1:.1f},64 {x0 + width},100 {x0},100" '
            f'fill="{PLANET_COLORS.get(current_maha_lord, "#888")}" fill-opacity="0.12"/>'
        )
        parts += _timeline_bar(
            antardashas, today, x0, 104, width, 26,
            lambda d: d.strftime("%m.%Y"), current_antar,
        )

    parts.append("</svg>")
    return "".join(parts)


# --- Sternenhimmel für das Deckblatt --------------------------------------

def zodiac_wheel_svg(size: int = 400) -> str:
    """Ring mit den zwölf Zeichen für das Geschenk-Deckblatt; die Mitte bleibt frei."""
    c = size / 2
    gold = "#c9a24a"
    point = lambda radius, degree: (c + radius * math.cos(math.radians(degree)),     # noqa: E731
                                    c + radius * math.sin(math.radians(degree)))
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {size} {size}">']
    for radius, width in ((0.49, 1.4), (0.475, 0.5), (0.37, 1.0), (0.355, 0.4)):
        parts.append(f'<circle cx="{c}" cy="{c}" r="{radius * size:.1f}" fill="none" stroke="{gold}" stroke-width="{width}"/>')
    for step in range(72):
        x1, y1 = point(0.355 * size, step * 5)
        x2, y2 = point((0.338 if step % 6 == 0 else 0.347) * size, step * 5)
        parts.append(f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" stroke="{gold}" stroke-width="0.6"/>')
    for index in range(12):
        x1, y1 = point(0.37 * size, index * 30 - 90)
        x2, y2 = point(0.475 * size, index * 30 - 90)
        parts.append(f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" stroke="{gold}" stroke-width="0.6"/>')
        x, y = point(0.4225 * size, index * 30 - 75)
        parts.append(f'<text x="{x:.1f}" y="{y + size * 0.018:.1f}" text-anchor="middle" fill="#e9c465" '
                     f'font-family="DejaVu Sans" font-size="{size * 0.052:.1f}">{chr(0x2648 + index)}</text>')
    parts.append("</svg>")
    return "".join(parts)


def starfield_svg(seed: int = 7, count: int = 90) -> str:
    """
    Dezente, deterministische Sterne (gleicher seed = gleiches Bild) als
    Hintergrund des dunklen Deckblatts — A4 in mm-Koordinaten.
    """
    import random

    rng = random.Random(seed)
    parts = [
        '<svg class="stars" xmlns="http://www.w3.org/2000/svg" viewBox="0 0 210 297" '
        'preserveAspectRatio="none">'
    ]
    for _ in range(count):
        x, y = rng.uniform(0, 210), rng.uniform(0, 297)
        r = rng.choice((0.18, 0.25, 0.32, 0.45))
        opacity = rng.uniform(0.25, 0.8)
        parts.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{r}" fill="#f4ecdc" fill-opacity="{opacity:.2f}"/>')
    parts.append("</svg>")
    return "".join(parts)
