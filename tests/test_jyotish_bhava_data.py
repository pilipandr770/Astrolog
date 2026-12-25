"""Целостность разметки docs/jyotish_bhava_effects.yaml (Brihat Jataka, гл. XX)."""
import os

import yaml

PATH = os.path.join(os.path.dirname(__file__), "..", "docs", "jyotish_bhava_effects.yaml")
PLANETS = ["Sun", "Moon", "Mars", "Mercury", "Jupiter", "Venus", "Saturn"]
SIGNS = {
    "Aries", "Taurus", "Gemini", "Cancer", "Leo", "Virgo", "Libra",
    "Scorpio", "Sagittarius", "Capricorn", "Aquarius", "Pisces",
}
TOPICS = {"illness", "disability", "children", "sexuality"}


def _load():
    with open(PATH, encoding="utf-8") as f:
        return yaml.safe_load(f)


def _quotes(data):
    """Все цитаты файла парами (passage, quote)."""
    for planet in data["planets"].values():
        for entry in planet["houses"].values():
            yield entry["passage"], entry["quote"]
            for quote in entry.get("signs", {}).values():
                yield entry["passage"], quote
            if "note" in entry:
                yield entry["note"]["passage"], entry["note"]["quote"]
        for entry in planet.get("in_sign", {}).values():
            yield entry["passage"], entry["quote"]


def test_every_planet_has_all_twelve_houses():
    planets = _load()["planets"]
    assert list(planets) == PLANETS
    for name, planet in planets.items():
        assert sorted(planet["houses"]) == list(range(1, 13)), name


def test_every_quote_is_verbatim_from_its_passage():
    data = _load()
    for passage, quote in _quotes(data):
        assert quote in data["passages"][passage]["text"], (passage, quote)


def test_references_point_to_a_text_of_their_own():
    planets = _load()["planets"]
    for name, planet in planets.items():
        for house, entry in planet["houses"].items():
            if "same_as" in entry:
                target = planets[entry["same_as"]]["houses"][house]
                assert "same_as" not in target, (name, house)


def test_signs_topics_and_general_rules_are_known():
    data = _load()
    for planet in data["planets"].values():
        assert set(planet.get("in_sign", {})) <= SIGNS
        for entry in planet["houses"].values():
            assert set(entry.get("signs", {})) <= SIGNS
            assert set(entry.get("topics", [])) <= TOPICS
    assert all(name in data["passages"] for name in data["general"])
