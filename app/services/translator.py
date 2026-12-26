"""
Feste Bot-Texte (Fragen nach Datum/Uhrzeit/Ort, Zahlungslink, Fehler) in die
Sprache des Kunden bringen. Die von Claude geschriebenen Antworten (Verkauf,
Teaser, Coach, Bericht) sind schon in der richtigen Sprache und gehen NICHT
hier durch (messaging.send_text(..., localize=False)).

Sprachsignal wie in claude_service._language_directive(): language_hint
(Whisper) oder language_sample (letzte aussagekräftige Textnachricht).
Ohne Signal, bei Deutsch oder bei einem Fehler bleibt der Text unverändert.
"""
import logging
from functools import lru_cache

from app.config import Config

logger = logging.getLogger(__name__)

_SYSTEM = (
    "You translate short messages of a chat bot for its customer. "
    "You get the customer's language as a language code or as a text sample written by the customer. "
    "If that language is German, or cannot be determined from the sample (only numbers, a date or a place name), "
    "return the MESSAGE exactly unchanged. Otherwise translate the MESSAGE into that language, informal 'you' "
    "where the language has it — except Russian and Ukrainian, where you always use the formal address "
    "(вы / Ви) and gender-neutral wording. Keep URLs, numbers, dates, prices, emojis and line breaks exactly as they are. "
    "Output only the message, nothing else."
)


def _client():
    import anthropic
    return anthropic.Anthropic()


@lru_cache(maxsize=1024)
def _translate(signal: str, text: str) -> str:
    resp = _client().messages.create(
        model=Config.TRANSLATE_MODEL,
        max_tokens=1200,
        system=_SYSTEM,
        messages=[{"role": "user", "content": f"CUSTOMER LANGUAGE: {signal}\n\nMESSAGE:\n{text}"}],
    )
    out = "".join(b.text for b in resp.content if getattr(b, "type", "") == "text").strip()
    return out or text


def language_signal(state: dict | None) -> str | None:
    state = state or {}
    chosen = (state.get("language") or "").strip()
    if chosen:
        return chosen
    hint = (state.get("language_hint") or "").strip()
    if hint:
        return hint
    sample = (state.get("language_sample") or "").strip()
    return f'sample: "{sample[:200]}"' if sample else None


def localize(state: dict | None, text: str) -> str:
    signal = language_signal(state)
    if not signal or not text or signal.lower() in ("de", "german", "deutsch"):
        return text
    try:
        return _translate(signal, text)
    except Exception:
        logger.exception("Übersetzung fehlgeschlagen — sende den Originaltext")
        return text
