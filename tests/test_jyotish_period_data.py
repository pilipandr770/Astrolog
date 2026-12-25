"""Целостность разметки docs/jyotish_period_rules.yaml (Jataka Chandrika)."""
import os
import re

import yaml

PATH = os.path.join(os.path.dirname(__file__), "..", "docs", "jyotish_period_rules.yaml")
SIGNS = [
    "Aries", "Taurus", "Gemini", "Cancer", "Leo", "Virgo", "Libra",
    "Scorpio", "Sagittarius", "Capricorn", "Aquarius", "Pisces",
]
PLANETS = {"Sun", "Moon", "Mars", "Mercury", "Jupiter", "Venus", "Saturn", "Rahu", "Ketu"}


def _load():
    with open(PATH, encoding="utf-8") as f:
        return yaml.safe_load(f)


def _entries(lagna):
    for key in ("good", "evil", "variant", "dispute"):
        if key in lagna:
            yield lagna[key]
    yield from lagna.get("raja_yoga", [])
    yield from lagna.get("other", [])


def test_every_sign_has_good_and_evil_planets_without_overlap():
    lagnas = _load()["lagnas"]
    assert list(lagnas) == SIGNS
    for sign, lagna in lagnas.items():
        good, evil = set(lagna["good"]["planets"]), set(lagna["evil"]["planets"])
        assert good and evil and good | evil <= PLANETS, sign
        assert not good & evil, sign


def test_every_quote_is_verbatim_from_its_passage():
    data = _load()
    for sign, lagna in data["lagnas"].items():
        for entry in _entries(lagna):
            assert entry["quote"] in data["passages"][entry["passage"]]["text"], (sign, entry)


def test_listed_planets_are_the_ones_the_quote_names():
    data = _load()
    sanskrit = {english: original for original, english in data["names"].items()}
    for sign, lagna in data["lagnas"].items():
        for key in ("good", "evil"):
            for planet in lagna[key]["planets"]:
                assert sanskrit[planet] in lagna[key]["quote"], (sign, key, planet)


def test_rules_point_to_existing_passages():
    data = _load()
    for section, names in data["rules"].items():
        assert all(name in data["passages"] for name in names), section


def test_nothing_about_killing_is_taken():
    for name, passage in _load()["passages"].items():
        assert not re.search(r"\b(death|die|dies|kill|kills|longevity)\b", passage["text"], re.I), name
