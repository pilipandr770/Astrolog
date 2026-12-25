"""
Jyotish nach zwei Büchern im Gemeineigentum: Brihat Jataka Kap. XX (Planeten in
den Häusern, docs/jyotish_bhava_effects.yaml) und Jataka Chandrika (Perioden je
Aszendent, docs/jyotish_period_rules.yaml).

Der Code wählt zur gerechneten Karte die Stellen aus den Büchern. Das
Sprachmodell übersetzt und erklärt sie nur — Zitate kommen immer von hier.

Der Bot nutzt noch app/services/jyotish.py (Effekte je Planetenpaar).
"""
import os
import re
from datetime import date
from functools import lru_cache

import yaml

from app.services import chart_svg, dasha

_DOCS = os.path.join(os.path.dirname(__file__), "..", "..", "docs")

SIGNS = (
    "Aries", "Taurus", "Gemini", "Cancer", "Leo", "Virgo", "Libra",
    "Scorpio", "Sagittarius", "Capricorn", "Aquarius", "Pisces",
)
LORDS = (
    "Mars", "Venus", "Mercury", "Moon", "Sun", "Mercury", "Venus",
    "Mars", "Jupiter", "Saturn", "Saturn", "Jupiter",
)
HOUSE_PLANETS = ("Sun", "Moon", "Mars", "Mercury", "Jupiter", "Venus", "Saturn")
NODES = ("Rahu", "Ketu")
# Zeichen (0 = Widder): erhöht, gefallen; die eigenen ergeben sich aus LORDS
EXALTED = {"Sun": 0, "Moon": 1, "Mars": 9, "Mercury": 5, "Jupiter": 3, "Venus": 11, "Saturn": 6}
DEBILITATED = {planet: (sign + 6) % 12 for planet, sign in EXALTED.items()}
OMITTED = "[…]"


@lru_cache(maxsize=None)
def _load(name: str) -> dict:
    with open(os.path.join(_DOCS, name), encoding="utf-8") as f:
        return yaml.safe_load(f)


def bhava_data() -> dict:
    return _load("jyotish_bhava_effects.yaml")


def period_data() -> dict:
    return _load("jyotish_period_rules.yaml")


def excerpt(text: str, omit: list[str]) -> str:
    """Zitat mit […] statt der ausgelassenen Stellen; "" wenn nichts übrig bleibt."""
    for piece in omit:
        text = text.replace(piece, OMITTED)
    text = re.sub(r"\[…\](?:[\s,;.]*\[…\])+", OMITTED, text)
    text = re.sub(r"(?<=\S)\[…\]", " " + OMITTED, text)
    text = re.sub(r"\[…\](?=\w)", OMITTED + " ", text)
    text = " ".join(text.split())
    return text if re.search(r"\w", text) else ""


# --- Zitate -----------------------------------------------------------------

def _bj(passage: str, text: str) -> dict:
    source = bhava_data()["passages"][passage]
    return {"book": "bj", "passage": passage, "number": source["verse"], "pages": source["pages"],
            "note": passage.endswith(("_note", "_note_a")), "text": text}


def _jc(passage: str, text: str | None = None) -> dict:
    source = period_data()["passages"][passage]
    return {"book": "jc", "passage": passage, "number": int(re.match(r"s(\d+)", passage).group(1)),
            "pages": source["pages"], "note": passage.endswith("_note"),
            "text": text or source["text"]}


def _unique(quotes: list[dict]) -> list[dict]:
    seen, kept = set(), []
    for quote in quotes:
        if quote["text"] and quote["text"] not in seen:
            seen.add(quote["text"])
            kept.append(quote)
    return kept


# --- Planeten in den Häusern ------------------------------------------------

def _house_quotes(planet: str, house: int, lagna: str) -> tuple[list[dict], bool]:
    """Zitate zu "Planet im Haus" und ob dabei etwas ausgelassen wurde."""
    entry = bhava_data()["planets"][planet]["houses"][house]
    omit = entry.get("omit", [])
    text = entry.get("signs", {}).get(lagna) or entry["quote"]
    quotes = [_bj(entry["passage"], excerpt(text, omit))]
    omitted = any(piece in text for piece in omit)
    if "note" in entry and lagna not in entry.get("signs", {}):
        note = entry["note"]["quote"]
        quotes.append(_bj(entry["note"]["passage"], excerpt(note, omit)))
        omitted = omitted or any(piece in note for piece in omit)
    if "same_as" in entry:
        more, more_omitted = _house_quotes(entry["same_as"], house, lagna)
        quotes += more
        omitted = omitted or more_omitted
    return quotes, omitted


def dignity(planet: str, sign_index: int) -> str:
    if EXALTED.get(planet) == sign_index:
        return "exalted"
    if DEBILITATED.get(planet) == sign_index:
        return "debilitated"
    return "own" if LORDS[sign_index] == planet else ""


def _house_block(planet: str, data: dict, lagna: str) -> dict:
    quotes, omitted = _house_quotes(planet, data["house"], lagna)
    in_sign = bhava_data()["planets"][planet].get("in_sign", {}).get(SIGNS[data["sign_index"]])
    if in_sign:
        quotes.append(_bj(in_sign["passage"], in_sign["quote"]))
    return {
        "id": planet, "kind": "house", "planet": planet, "house": data["house"],
        "sign_index": data["sign_index"], "dignity": dignity(planet, data["sign_index"]),
        "quotes": _unique(quotes), "omitted": omitted,
    }


# --- Aszendent und Perioden -------------------------------------------------

def verdict(lagna: str, planet: str) -> str:
    """"good", "evil", "variant" (nur nach der zweiten Lesart ungünstig) oder ""."""
    entry = period_data()["lagnas"][lagna]
    for key in ("good", "evil"):
        if planet in entry[key]["planets"]:
            return key
    return "variant" if planet in entry.get("variant", {}).get("evil", []) else ""


def _lagna_block(lagna: str) -> dict:
    entry = period_data()["lagnas"][lagna]
    parts = [entry["good"], entry["evil"], *entry.get("raja_yoga", []), *entry.get("other", [])]
    if "variant" in entry:
        parts.append(entry["variant"])
    passages = sorted({part["passage"] for part in parts}, key=lambda p: int(p[1:]))
    quotes = [_jc(p) for p in passages]
    if "dispute" in entry:
        quotes.append(_jc(entry["dispute"]["passage"], entry["dispute"]["quote"]))
    return {"id": "lagna", "kind": "lagna", "quotes": _unique(quotes)}


def _lagna_quotes_about(lagna: str, planet: str) -> list[dict]:
    entry = period_data()["lagnas"][lagna]
    quotes = [_jc(entry[key]["passage"], entry[key]["quote"])
              for key in ("good", "evil") if planet in entry[key]["planets"]]
    quotes += [_jc(part["passage"], part["quote"])
               for part in [*entry.get("raja_yoga", []), *entry.get("other", [])] if planet in part["planets"]]
    if planet in entry.get("variant", {}).get("evil", []):
        quotes.append(_jc(entry["variant"]["passage"], entry["variant"]["quote"]))
    if entry.get("dispute", {}).get("planet") == planet:
        quotes.append(_jc(entry["dispute"]["passage"], entry["dispute"]["quote"]))
    return quotes


def _period_block(level: str, period: dict, houses: dict, lagna: str, partner: str) -> dict:
    planet = period["lord"]
    lagna_index = SIGNS.index(lagna)
    owned = [h for h in range(1, 13) if LORDS[(lagna_index + h - 1) % 12] == planet]
    quotes = _lagna_quotes_about(lagna, planet)
    # Herrschaftsregel nur, wo das Buch den Planeten für den Aszendenten nicht nennt
    if not verdict(lagna, planet) and {3, 5, 6, 9, 11} & set(owned):
        quotes.append(_jc("s5"))
    if planet in NODES:
        quotes.append(_jc("s12"))
        data = houses[planet]
        joined = any(n != planet and d["sign_index"] == data["sign_index"] for n, d in houses.items())
        if data["house"] in (1, 4, 5, 7, 9, 10) and joined:
            quotes.append(_jc("s19"))
    if level == "antar" and {planet, partner} == {"Venus", "Saturn"}:
        quotes.append(_jc("s39"))
    return {
        "id": level, "kind": "period", "planet": planet, "verdict": verdict(lagna, planet),
        "owns": owned, "house": houses[planet]["house"], "sign_index": houses[planet]["sign_index"],
        "start": period["start_date"].isoformat(), "end": period["end_date"].isoformat(),
        "quotes": _unique(quotes),
    }


def analyze(houses: dict, birth_date: date, today: date) -> dict:
    """
    houses — aus ephemeris.assign_houses() (mit "longitude", "sign_index",
    "house"). Ergebnis ist JSON-fähig. ValueError, wenn heute außerhalb des
    120-Jahres-Zyklus liegt.
    """
    lagna = SIGNS[chart_svg.ascendant_sign_index(houses)]
    moon = houses["Moon"]["longitude"]
    mahadashas = dasha.compute_mahadasha_sequence(moon, birth_date)
    current = dasha.compute_current_dasha(moon, birth_date, today)
    maha, antar = current["mahadasha"], current["antardasha"]
    if maha is None or antar is None:
        raise ValueError("Datum außerhalb des Dasha-Zyklus")

    blocks = [
        _lagna_block(lagna),
        _period_block("maha", maha, houses, lagna, antar["lord"]),
        _period_block("antar", antar, houses, lagna, maha["lord"]),
        {"id": "rules", "kind": "rules", "quotes": [_jc("s76"), _jc("s28")]},
        *(_house_block(planet, houses[planet], lagna) for planet in HOUSE_PLANETS),
        {"id": "strength", "kind": "strength",
         "quotes": [_bj(p, bhava_data()["passages"][p]["text"]) for p in ("v11", "v11_note")]},
    ]
    antardashas = [
        {"planet": part["lord"], "start": part["start_date"].isoformat(), "end": part["end_date"].isoformat(),
         "verdict": verdict(lagna, part["lord"]), "current": part["start_date"] == antar["start_date"]}
        for part in dasha.compute_antardasha_sequence(maha)
    ]
    after = next((m for m in mahadashas if m["start_date"] >= maha["end_date"]), None)
    return {
        "lagna": lagna, "today": today.isoformat(), "blocks": blocks, "antardashas": antardashas,
        "next_maha": {"planet": after["lord"], "start": after["start_date"].isoformat()} if after else None,
    }
