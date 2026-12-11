import sys
import os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from datetime import date

from app.services import chart_svg, dasha


def _houses():
    # Lagna = Stier (sign_index 1): Sonne im Widder (0) -> Haus 12,
    # Mond im Krebs (3) -> Haus 3, Jupiter im Stier (1) -> Haus 1.
    return {
        "Sun": {"sign_index": 0, "degree": 23.4, "house": 12},
        "Moon": {"sign_index": 3, "degree": 5.9, "house": 3},
        "Jupiter": {"sign_index": 1, "degree": 14.0, "house": 1},
    }


def test_ascendant_sign_index_reconstructed_from_houses():
    assert chart_svg.ascendant_sign_index(_houses()) == 1
    assert chart_svg.ascendant_sign_index({}) is None


def test_north_indian_chart_contains_glyphs_degrees_and_sign_numbers():
    svg = chart_svg.north_indian_chart_svg(_houses())
    assert svg.startswith("<svg") and svg.endswith("</svg>")
    assert "☉" in svg and "23°" in svg
    assert "☽" in svg and "♃" in svg
    # Haus 1 trägt das Lagna-Zeichen (Stier = 2), Haus 12 den Widder (1)
    assert ">2</text>" in svg and ">1</text>" in svg and ">12</text>" in svg


def test_north_indian_chart_without_houses_still_valid():
    svg = chart_svg.north_indian_chart_svg({})
    assert svg.startswith("<svg") and "</svg>" in svg


def test_dasha_timeline_marks_today_and_shows_antardashas():
    birth = date(1995, 5, 7)
    mahadashas = dasha.compute_mahadasha_sequence(120.0, birth)
    today = date(2026, 7, 12)
    current = dasha.compute_current_dasha(120.0, birth, today)["mahadasha"]
    svg = chart_svg.dasha_timeline_svg(
        mahadashas, dasha.compute_antardasha_sequence(current), today, birth,
    )
    assert svg.startswith("<svg") and svg.endswith("</svg>")
    assert chart_svg.PLANET_GLYPHS[current["lord"]] in svg
    assert "<polygon" in svg  # Heute-Marker / Verbindung
    assert str(birth.year) in svg


def test_dasha_timeline_without_antardashas():
    birth = date(1990, 1, 1)
    svg = chart_svg.dasha_timeline_svg(
        dasha.compute_mahadasha_sequence(10.0, birth), None, date(2026, 1, 1), birth,
    )
    assert svg.startswith("<svg") and svg.endswith("</svg>")


def test_starfield_is_deterministic():
    assert chart_svg.starfield_svg(seed=3) == chart_svg.starfield_svg(seed=3)
