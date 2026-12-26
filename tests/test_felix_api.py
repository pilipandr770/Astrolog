import sys
import os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import base64
from unittest.mock import patch

import pytest
from flask import Flask

from app import db as app_db
from app.config import Config
from app.models import conversation_state
from app.routes import felix_api
from app.services import claude_service, felix_reports, report_generator

TOKEN = "t" * 40
REF = "order-0123456789"
GEO = {"lat": 52.52, "lon": 13.405, "tz_name": "Europe/Berlin", "display_name": "Berlin, Deutschland"}
DATA = {"ref": REF, "method": "lal_kitab", "birth_date": "1990-05-15", "birth_time": "14:30",
        "birth_place": "Berlin", "language_sample": "Hallo, ich möchte wissen, wie es beruflich weitergeht."}


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(Config, "DATABASE_PATH", str(tmp_path / "bot.db"))
    monkeypatch.setattr(Config, "FELIX_API_TOKEN", TOKEN)
    monkeypatch.setattr(report_generator, "REPORTS_DIR", str(tmp_path / "reports"))
    app_db.init_db()
    app = Flask(__name__)
    app.register_blueprint(felix_api.felix_api_bp)
    app.config.update(TESTING=True)
    with app.test_client() as c:
        c.environ_base["HTTP_AUTHORIZATION"] = f"Bearer {TOKEN}"
        yield c


class SyncThread:
    def __init__(self, target, args=(), **kw):
        self.target, self.args = target, args

    def start(self):
        self.target(*self.args)


def test_disabled_without_token(client, monkeypatch):
    monkeypatch.setattr(Config, "FELIX_API_TOKEN", "")
    assert client.post("/api/felix/check", json=DATA).status_code == 404


def test_wrong_token_is_forbidden(client):
    r = client.post("/api/felix/check", json=DATA, headers={"Authorization": "Bearer nope"})
    assert r.status_code == 403
    r = client.post("/api/felix/check", json=DATA, headers={"Authorization": ""})
    assert r.status_code == 403


def test_check_resolves_place(client):
    with patch.object(felix_reports.geocoding, "geocode_place", return_value=GEO):
        r = client.post("/api/felix/check", json=DATA)
    assert r.status_code == 200 and r.json == {"ok": True, "place": "Berlin, Deutschland", "tz": "Europe/Berlin"}


@pytest.mark.parametrize("patch_fields,message", [
    ({"birth_date": "1890-01-01"}, "1900"),
    ({"birth_date": "morgen"}, "Geburtsdatum"),
    ({"birth_time": "25:99"}, "Geburtszeit"),
    ({"birth_place": " "}, "Geburtsort"),
])
def test_check_rejects_bad_input(client, patch_fields, message):
    with patch.object(felix_reports.geocoding, "geocode_place", return_value=GEO):
        r = client.post("/api/felix/check", json={**DATA, **patch_fields})
    assert r.status_code == 422 and message in r.json["error"]


def test_check_unknown_place(client):
    with patch.object(felix_reports.geocoding, "geocode_place", side_effect=ValueError("x")):
        r = client.post("/api/felix/check", json=DATA)
    assert r.status_code == 422 and "nicht gefunden" in r.json["error"]


def test_bad_ref_is_rejected(client):
    r = client.post("/api/felix/reports", json={**DATA, "ref": "../../etc"})
    assert r.status_code == 422
    assert client.get("/api/felix/reports/..%2Fx").status_code in (404, 422)


def test_report_end_to_end_with_real_chart_and_pdf(client):
    """Echte Karte und echtes PDF; nur Ortssuche und Claude sind ersetzt."""
    with patch.object(felix_reports.geocoding, "geocode_place", return_value=GEO), \
         patch.object(felix_api.threading, "Thread", SyncThread), \
         patch.object(felix_reports.claude_service, "generate_interpretation",
                      return_value="# Dein Bericht\n\nText mit Wirkung.") as claude:
        r = client.post("/api/felix/reports", json=DATA)
        assert r.status_code == 202 and r.json["status"] == "running"
        done = client.get(f"/api/felix/reports/{REF}")
        # zweiter Aufruf mit gleicher Referenz startet nichts Neues
        again = client.post("/api/felix/reports", json=DATA)
    assert done.json["status"] == "done"
    assert done.json["interpretation"].startswith("# Dein Bericht")
    assert base64.b64decode(done.json["pdf_base64"]).startswith(b"%PDF")
    assert again.status_code == 200 and again.json["status"] == "done"
    assert claude.call_count == 1
    state = conversation_state.get_or_create(f"felix:{REF}")
    # die Sprachprobe des Kunden steuert die Sprache des Berichts
    assert claude.call_args[0][0]["language_sample"].startswith("Hallo, ich möchte")
    assert state["state"] == "report_sent" and state["astro_method"] == "lal_kitab"


def test_failed_report_is_reported(client):
    with patch.object(felix_reports.geocoding, "geocode_place", return_value=GEO), \
         patch.object(felix_api.threading, "Thread", SyncThread), \
         patch.object(felix_reports.claude_service, "generate_interpretation", side_effect=RuntimeError("API down")):
        client.post("/api/felix/reports", json=DATA)
        r = client.get(f"/api/felix/reports/{REF}")
    assert r.json["status"] == "failed"


def test_unknown_report(client):
    assert client.get("/api/felix/reports/unbekannt-12345").json["status"] == "unknown"


def test_ask_uses_stored_report_and_keeps_history(client):
    conversation_state.get_or_create(f"felix:{REF}")
    conversation_state.update(f"felix:{REF}", state="report_sent", last_interpretation="Bericht", astro_method="lal_kitab",
                              birth_date="1990-05-15", birth_time="14:30", birth_lat=52.52, birth_lon=13.405,
                              birth_tz="Europe/Berlin", birth_place="Berlin")
    with patch.object(felix_reports.report_generator, "compute_today_snapshot", return_value=None), \
         patch.object(felix_reports.claude_service, "generate_post_report_reply", return_value=("Antwort", False)) as reply:
        r1 = client.post(f"/api/felix/reports/{REF}/ask", json={"message": "Und die Liebe?"})
        r2 = client.post(f"/api/felix/reports/{REF}/ask", json={"message": "Mehr dazu?"})
    assert r1.json == {"reply": "Antwort"}
    assert reply.call_args[0][1] == "Bericht"
    assert len(reply.call_args[0][2]) == 2  # Frage + Antwort der ersten Runde
    assert r2.status_code == 200


def test_ask_without_report_or_message(client):
    r = client.post("/api/felix/reports/unbekannt-12345/ask", json={"message": "Hallo"})
    assert r.status_code == 422
    conversation_state.get_or_create(f"felix:{REF}")
    assert client.post(f"/api/felix/reports/{REF}/ask", json={"message": " "}).status_code == 422


def test_erase_removes_state_and_pdf(client):
    with patch.object(felix_reports.geocoding, "geocode_place", return_value=GEO), \
         patch.object(felix_api.threading, "Thread", SyncThread), \
         patch.object(felix_reports.claude_service, "generate_interpretation", return_value="# Bericht"):
        client.post("/api/felix/reports", json=DATA)
    assert os.path.exists(felix_reports.pdf_path(REF))
    assert client.delete(f"/api/felix/reports/{REF}").json == {"status": "deleted"}
    assert not os.path.exists(felix_reports.pdf_path(REF))
    assert client.get(f"/api/felix/reports/{REF}").json["status"] == "unknown"
    assert client.delete("/api/felix/reports/..x").status_code in (404, 422)


def test_ask_language_follows_current_message(client):
    conversation_state.get_or_create(f"felix:{REF}")
    conversation_state.update(f"felix:{REF}", state="report_sent", last_interpretation="Bericht", astro_method="lal_kitab",
                              birth_date="1990-05-15", birth_time="14:30", birth_lat=52.52, birth_lon=13.405,
                              birth_tz="Europe/Berlin", birth_place="Berlin", language_sample="Hallo")
    with patch.object(felix_reports.report_generator, "compute_today_snapshot", return_value=None), \
         patch.object(felix_reports.claude_service, "generate_post_report_reply", return_value=("ok", False)) as reply:
        client.post(f"/api/felix/reports/{REF}/ask", json={"message": "Расскажи подробнее про работу в этом месяце"})
        client.post(f"/api/felix/reports/{REF}/ask", json={"message": "ok"})
    assert reply.call_args_list[0][0][0]["language_sample"].startswith("Расскажи")
    assert reply.call_args_list[1][0][0]["language_sample"] == "Hallo"


def test_explicit_language_is_stored_and_reaches_claude(client):
    with patch.object(felix_reports.geocoding, "geocode_place", return_value=GEO), \
         patch.object(felix_api.threading, "Thread", SyncThread), \
         patch.object(felix_reports.claude_service, "generate_interpretation", return_value="# Звіт") as claude:
        client.post("/api/felix/reports", json={**DATA, "language": "uk"})
    assert claude.call_args[0][0]["language"] == "Ukrainisch"
    assert conversation_state.get_or_create(f"felix:{REF}")["language"] == "Ukrainisch"
    assert claude_service._language_directive(claude.call_args[0][0]).startswith("Schreibe die gesamte Antwort auf Ukrainisch")
