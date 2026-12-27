"""
Rückfragen an die KI zu einem fertigen Bericht. Grundlage ist nur, was in diesem
Bericht steht. Name und Geburtsdatum der Numerologie gehen auch hier nicht an das
Sprachmodell.
"""
import json
import time
from datetime import date

from app.config import Config
from app.services import tarot
from app.web import horoscope, i18n, jyotish, membership, numerology, service, store

QUESTION_LENGTH = (3, 600)
HISTORY_KEPT = 12


class NoQuota(Exception):
    pass


def _lines(*values) -> str:
    return "\n".join(str(value) for value in values if value)


def _sections(sections: list[dict]) -> str:
    return "\n\n".join(_lines(
        f"## {s.get('heading', s.get('id'))}",
        " ".join(s.get("facts", [])),
        *(f"Zitat ({q.get('ref') or q.get('source')}): {q['text']}" for q in s.get("quotes", [])),
        s.get("translation") and f"Übersetzung: {s['translation']}",
        s.get("for_you") and f"Erklärung im Bericht: {s['for_you']}",
    ) for s in sections)


def context(reading: dict) -> str:
    """Der Bericht als Text, so wie ihn die Person gelesen hat."""
    result = json.loads(reading["interpretation"])
    lang = reading["lang"]
    if reading["service"] == horoscope.SERVICE:
        return "Dienst: Horoskop nach dem System Lal Kitab\n\n" + result["markdown"]

    if reading["service"] == horoscope.JYOTISH:
        book = jyotish.present(result, lang)
        periods = "; ".join(f"{p['planet']} {p['start']}–{p['end']} ({p['mark']})" for p in book["antardashas"])
        front = [f"{part['heading']}: {' '.join(part['paragraphs'])}".lstrip(": ")
                 for part in [*book["overview"], *book["themes"]]]
        return _lines(
            "Dienst: Jyotish-Horoskop (Brihat Jataka und Jataka Chandrika)", *front, " ".join(book["now"]),
            _sections(book["sections"]),
            periods and f"Unterperioden: {periods}", book["next_maha"],
            book["summary"] and "Zusammenfassung: " + " ".join(book["summary"]), *book["key_points"],
        )

    if reading["service"] == numerology.SERVICE:
        texts = result["model"]["texts"]
        sections = [
            {**numerology._for_model(block, result["calc"], lang), "heading": block["id"],
             "facts": [numerology._for_model(block, result["calc"], lang)["facts"]], **texts.get(block["id"], {})}
            for block in result["blocks"] if block["quotes"]
        ]
        book = numerology.present(result, lang)
        front = [f"{part['heading']}: {' '.join(part['paragraphs'])}".lstrip(": ")
                 for part in [*book["overview"], *book["themes"]]]
        return _lines(
            "Dienst: Zahlen nach Cheiro's Book of Numbers",
            f"Geburtszahl {result['calc']['birth_number']}, Namenszahl {result['calc']['name_number']}",
            *front, " ".join(book["lucky"]), _sections(sections),
            book["summary"] and "Zusammenfassung: " + " ".join(book["summary"]), *book["key_points"],
        )

    cards = [f"{part['heading']}: {' '.join(part['paragraphs'])}".lstrip(": ")
             for part in tarot.overview_parts(result)]
    for card, text in zip(service.spread_of(reading), result["cards"]):
        cards.append(_lines(
            f"## {card['number']}. {text['position_name']}: {text['card_name']}"
            + (" (umgekehrt)" if card["reversed"] else ""),
            text.get("front"),
            f"Zitat (Waite): {card['meaning']}",
            f"Übersetzung: {text['translation']}", f"Erklärung im Bericht: {text['for_you']}",
        ))
    return _lines(
        "Dienst: Tarot (A. E. Waite, The Pictorial Key to the Tarot)",
        f"Frage an die Karten: {reading['question']}", "\n\n".join(cards),
        "Zusammenfassung: " + result["summary"], *result.get("key_points", []),
    )


def window(service_name: str) -> tuple[int, int]:
    """(Tage, Fragen) des Chats, den ein einzeln bezahlter Bericht enthält."""
    if service_name == "tarot":
        return Config.CHAT_TAROT_DAYS, Config.CHAT_TAROT_QUESTIONS
    return Config.CHAT_REPORT_DAYS, Config.CHAT_REPORT_QUESTIONS


def open_until(reading: dict) -> int:
    return (reading["ready_at"] or reading["updated_at"]) + window(reading["service"])[0] * 86400


def _own_chat(reading: dict) -> bool:
    # Berichte aus dem Abo haben keinen eigenen Chat, ihre Fragen zählen zum Abo
    return not reading["redeemed_at"] and time.time() < open_until(reading)


def _subscription(reading: dict, user_id: int | None) -> dict | None:
    subscription = membership.active(user_id)
    if subscription and membership.covers_chat(subscription, reading["service"]):
        return subscription
    return None


def left(reading: dict, user_id: int | None) -> dict:
    """Offene Fragen zu diesem Bericht: "total", davon "included" bis "until";
    "expired", wenn die enthaltene Chat-Zeit vorbei ist."""
    included = 0
    if _own_chat(reading):
        included = max(0, window(reading["service"])[1] - store.questions_included(reading["id"]))
    subscription = _subscription(reading, user_id)
    paid = membership.messages_left(subscription) if subscription else 0
    return {
        "included": included, "total": included + paid,
        "until": open_until(reading) if included else None,
        "expired": not reading["redeemed_at"] and time.time() >= open_until(reading),
    }


def _reserve(reading: dict, user_id: int | None, question: str) -> int:
    message_id = None
    if _own_chat(reading):
        message_id = store.add_included_question(reading["id"], question, window(reading["service"])[1])
    if not message_id:
        subscription = _subscription(reading, user_id)
        if subscription:
            message_id = store.add_subscription_question(
                reading["id"], question, subscription, membership.message_limit(subscription["plan"]))
    if not message_id:
        raise NoQuota()
    return message_id


def ask(reading: dict, user_id: int | None, question: str) -> None:
    """Bucht die Frage, holt die Antwort. Scheitert die Antwort, zählt die Frage nicht."""
    from app.services import claude_service

    history = [{"role": m["role"], "content": m["text"]} for m in store.messages_of(reading["id"])][-HISTORY_KEPT:]
    while history and history[0]["role"] != "user":
        history.pop(0)
    message_id = _reserve(reading, user_id, question)
    try:
        answer = claude_service.generate_consultation(
            {"language": service.LANGUAGE_NAMES[reading["lang"]]},
            context(reading), history, question,
            today=date.today().strftime("%d.%m.%Y"),
            lal_kitab=reading["service"] == horoscope.SERVICE,
        )
    except Exception:
        store.delete_message(message_id)
        raise
    store.add_answer(message_id, answer)
