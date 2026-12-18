"""
Interne API für den KI-Freelancer Felix (felix.andrii-it.de): Felix verkauft das
Horoskop auf seiner Website und lässt Berechnung, Text und PDF von diesem
Dienst erstellen. Nur mit Bearer-Token (FELIX_API_TOKEN); ohne gesetzten Token
sind alle Adressen abgeschaltet (404).

POST /api/felix/check          Geburtsdaten + Ort prüfen (ohne Kosten)
POST /api/felix/reports        Bericht in Auftrag geben (202, läuft 1-3 Minuten im Hintergrund)
GET  /api/felix/reports/<ref>  Stand abfragen; bei "done" Text + PDF (Base64)
DELETE /api/felix/reports/<ref>     Daten und PDF löschen
POST /api/felix/reports/<ref>/ask   Rückfrage zum Bericht (Coach)
"""
import base64
import hmac
import logging
import threading

from flask import Blueprint, jsonify, request

from app.config import Config
from app.models import conversation_state
from app.services import felix_reports

logger = logging.getLogger(__name__)
felix_api_bp = Blueprint("felix_api", __name__, url_prefix="/api/felix")

MAX_PDF_BYTES = 8 * 1024 * 1024
_BUSY: set[str] = set()
_BUSY_LOCK = threading.Lock()


@felix_api_bp.before_request
def _auth():
    token = Config.FELIX_API_TOKEN
    if not token:
        return jsonify({"error": "not found"}), 404
    sent = request.headers.get("Authorization", "")
    if not sent.startswith("Bearer ") or not hmac.compare_digest(sent[7:].encode(), token.encode()):
        return jsonify({"error": "forbidden"}), 403
    return None


def _error(exc: Exception):
    if isinstance(exc, felix_reports.InputError):
        return jsonify({"error": str(exc)}), 422
    logger.exception("Felix-API-Fehler")
    return jsonify({"error": "Interner Fehler beim Erstellen. Bitte später erneut versuchen."}), 500


@felix_api_bp.post("/check")
def check():
    try:
        fields = felix_reports.parse_birth(request.get_json(silent=True) or {})
    except Exception as exc:
        return _error(exc)
    return jsonify({"ok": True, "place": fields["birth_place"], "tz": fields["birth_tz"]})


def _run(ref: str, data: dict) -> None:
    try:
        felix_reports.build(ref, data)
    except Exception as exc:
        if not isinstance(exc, felix_reports.InputError):
            logger.exception("Felix-Bericht fehlgeschlagen (%s)", ref)
        conversation_state.update(f"felix:{ref}", state="report_failed", last_interpretation=str(exc)[:300])
    finally:
        with _BUSY_LOCK:
            _BUSY.discard(ref)


@felix_api_bp.post("/reports")
def create_report():
    """Startet die Erstellung im Hintergrund (1-3 Minuten) -> 202. Wiederholung mit gleicher Referenz ist harmlos."""
    data = request.get_json(silent=True) or {}
    ref = str(data.get("ref", ""))
    try:
        key = felix_reports.key_for(ref)
        if data.get("method") not in felix_reports.METHODS:
            raise felix_reports.InputError("Unbekannte Methode.")
    except Exception as exc:
        return _error(exc)
    state = conversation_state.get_or_create(key)
    if state.get("state") == "report_sent":
        return jsonify({"status": "done"}), 200
    with _BUSY_LOCK:
        if ref in _BUSY:
            return jsonify({"status": "running"}), 202
        _BUSY.add(ref)
    threading.Thread(target=_run, args=(ref, data), name=f"felix-report-{ref[:8]}", daemon=True).start()
    return jsonify({"status": "running"}), 202


@felix_api_bp.get("/reports/<ref>")
def get_report(ref: str):
    try:
        key = felix_reports.key_for(ref)
    except Exception as exc:
        return _error(exc)
    state = conversation_state.get_or_create(key)
    st = state.get("state")
    if st == "report_failed":
        return jsonify({"status": "failed", "error": state.get("last_interpretation") or ""}), 200
    if st != "report_sent":
        return jsonify({"status": "running" if ref in _BUSY else "unknown"}), 200
    path = felix_reports.pdf_path(ref)
    try:
        with open(path, "rb") as fh:
            pdf = fh.read(MAX_PDF_BYTES + 1)
    except OSError:
        return jsonify({"status": "failed", "error": "PDF nicht gefunden"}), 200
    if len(pdf) > MAX_PDF_BYTES:
        return jsonify({"status": "failed", "error": "PDF zu groß"}), 200
    return jsonify({"status": "done", "interpretation": state["last_interpretation"],
                    "calendar_end_date": state.get("report_calendar_end_date"),
                    "place": state.get("birth_place"), "pdf_base64": base64.b64encode(pdf).decode()})


@felix_api_bp.delete("/reports/<ref>")
def delete_report(ref: str):
    if ref in _BUSY:
        return jsonify({"error": "Bericht wird gerade erstellt."}), 409
    try:
        felix_reports.erase(ref)
    except Exception as exc:
        return _error(exc)
    return jsonify({"status": "deleted"})


@felix_api_bp.post("/reports/<ref>/ask")
def ask(ref: str):
    try:
        reply = felix_reports.ask(ref, (request.get_json(silent=True) or {}).get("message", ""))
    except Exception as exc:
        return _error(exc)
    return jsonify({"reply": reply})
