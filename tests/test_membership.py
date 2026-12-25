"""Abos, Rückfragen und Kündigungsknopf der Website — Stripe und KI sind Attrappen."""
import json
import re
import time
from types import SimpleNamespace

import pytest

from test_web import _buy, _client, _drawn, _get, _post, site  # noqa: F401  (site ist eine Fixture)
from app.config import Config
from app.services import claude_service, pdf_generator, stripe_service
from app.web import consult, grant, membership, service, store

EMAIL = "abo@example.org"
NOW = int(time.time())


@pytest.fixture()
def shop(site, monkeypatch):
    for name, value in {"SUB_MONTH_PRICE_EUR": "14.99", "SUB_ALL_PRICE_EUR": "29,99", "FOLLOWUP_QUESTIONS": 2,
                        "SUB_MONTH_MESSAGES": 3, "SUB_ALL_MESSAGES": 10}.items():
        monkeypatch.setattr(Config, name, value)
    fakes = SimpleNamespace(
        site=site, checkouts=[], complete=False, cancels=[], ended=[], expired=[], asked=[], broken=False,
        state={"status": "active", "period_start": NOW - 10, "period_end": NOW + 30 * 86400, "cancel_at_end": False},
    )

    def checkout(reference, success_url, **kwargs):
        fakes.checkouts.append({"reference": reference, "success_url": success_url, **kwargs})
        return {"id": f"cs_sub_{len(fakes.checkouts)}", "url": "https://checkout.stripe.com/sub"}

    def get_session(session_id):
        if session_id.startswith("cs_sub_"):
            return SimpleNamespace(status="complete" if fakes.complete else "open", url="https://checkout.stripe.com/sub",
                                   payment_status="paid" if fakes.complete else "unpaid", subscription="sub_1")
        return SimpleNamespace(status="open", url="https://checkout.stripe.com/pay")

    def answer(birth_data, report, history, question, today, lal_kitab=False):
        if fakes.broken:
            raise ValueError("leer")
        fakes.asked.append({"report": report, "history": history, "question": question, "language": birth_data})
        return f"Antwort {len(fakes.asked)} <b>"

    monkeypatch.setattr(stripe_service, "create_subscription_session", checkout)
    monkeypatch.setattr(stripe_service, "get_session", get_session)
    monkeypatch.setattr(stripe_service, "get_subscription", lambda sid: dict(fakes.state))
    monkeypatch.setattr(stripe_service, "set_cancel_at_period_end", lambda sid, value: fakes.cancels.append((sid, value)))
    monkeypatch.setattr(stripe_service, "cancel_subscription", lambda sid: fakes.ended.append(sid))
    monkeypatch.setattr(stripe_service, "expire_session", lambda sid: fakes.expired.append(sid))
    monkeypatch.setattr(claude_service, "generate_consultation", answer)
    return fakes


def _login(shop, client, email=EMAIL):
    _post(client, "/de/plans", email=email)
    link = re.search(r"https://astro\.example(\S+)", shop.site.mails[-1][2]).group(1)
    assert link.endswith("?next=plans")
    assert _post(client, link).headers["Location"] == "/de/plans"
    return store.find_user(email)


def _subscribe(shop, client, plan="month", email=EMAIL):
    user = _login(shop, client, email)
    response = _post(client, "/de/plans", plan=plan, terms="1", digital="1")
    assert response.headers["Location"] == "https://checkout.stripe.com/sub"
    shop.complete = True
    _get(client, "/de/plans?done=1")
    return user


def _paid(shop, client):
    reading_id = _drawn(client)
    _buy(client, reading_id)
    shop.site.paid = True
    _get(client, f"/de/reading/{reading_id}/status")
    assert store.get_reading(reading_id)["status"] == "ready"
    return reading_id


def _ask(client, reading_id, question="Was heißt das für meine Arbeit?"):
    return _post(client, f"/de/reading/{reading_id}/ask", question=question)


def _page(client, reading_id):
    return _get(client, f"/de/reading/{reading_id}").get_data(as_text=True)


def test_a_paid_report_includes_a_few_questions(shop):
    client = _client(shop.site)
    reading_id = _paid(shop, client)
    assert "Offene Fragen: 2" in _page(client, reading_id)

    assert _ask(client, reading_id).headers["Location"].endswith(f"/de/reading/{reading_id}#consult")
    page = _page(client, reading_id)
    assert "Antwort 1 &lt;b&gt;" in page and "Offene Fragen: 1" in page
    assert "Frage an die Karten" in shop.asked[0]["report"] and shop.asked[0]["history"] == []
    _ask(client, reading_id, "Und im Herbst?")
    assert [m["role"] for m in shop.asked[1]["history"]] == ["user", "assistant"]

    assert "error_quota" in _ask(client, reading_id).headers["Location"]
    assert len(shop.asked) == 2
    page = _page(client, reading_id)
    assert "keine Fragen mehr offen" in page and 'name="question"' not in page


def test_a_failed_answer_costs_nothing_and_keeps_the_question(shop):
    client = _client(shop.site)
    reading_id = _paid(shop, client)
    shop.broken = True
    location = _ask(client, reading_id, "Bleibt die Frage stehen?").headers["Location"]
    assert "ask=error_ask_failed" in location
    page = _page(client, reading_id + "?ask=error_ask_failed")
    assert "Bleibt die Frage stehen?</textarea>" in page and "Offene Fragen: 2" in page
    assert store.messages_of(reading_id) == []
    assert "error_ask&" not in _ask(client, reading_id, "x" * 601).headers["Location"]
    # fremde Meldungsschlüssel aus der Adresszeile bringen die Seite nicht zum Absturz
    assert _get(client, f"/de/reading/{reading_id}?ask=error_nope").status_code == 200


def test_questions_need_the_own_finished_report(shop):
    owner, stranger = _client(shop.site), _client(shop.site)
    reading_id = _paid(shop, owner)
    assert _ask(stranger, reading_id).status_code == 404
    unpaid = _drawn(owner)
    assert _ask(owner, unpaid).status_code == 404
    assert 'id="consult"' not in _page(owner, unpaid)


def test_numbers_context_names_neither_person_nor_birthday(shop):
    client = _client(shop.site)
    response = _post(client, "/de/numerology", name="Lloyd George", birth_date="1990-01-02")
    reading = store.get_reading(response.headers["Location"].rsplit("/", 1)[1])
    from app.web import numerology

    result = numerology.analyze(reading)
    texts = {b["id"]: {"translation": "Übersetzt", "for_you": "Erklärt"} for b in result["blocks"]}
    result["model"] = {"texts": texts, "summary": "Kurz.", "key_points": ["Eins."]}
    text = consult.context({**reading, "interpretation": json.dumps(result)})
    assert "Namenszahl" in text and "Erklärt" in text
    for secret in ("Lloyd", "George\n", "1990", "02.01."):
        assert secret not in text


def test_an_abo_needs_a_confirmed_address_and_consent(shop):
    client = _client(shop.site)
    page = _get(client, "/de/plans").get_data(as_text=True)
    assert "14,99 € im Monat" in page and "29,99 € im Monat" in page
    assert _post(client, "/de/plans", plan="month", terms="1", digital="1").status_code == 422  # ohne Anmeldung
    _post(client, "/de/plans", email=EMAIL)
    assert not shop.checkouts and store.find_user(EMAIL) is None     # Konto erst nach dem Klick auf den Link

    user = _login(shop, client)
    assert _post(client, "/de/plans", plan="month").status_code == 422
    _post(client, "/de/plans", plan="month", terms="1", digital="1")
    checkout = shop.checkouts[0]
    assert checkout["price_eur"] == "14.99" and checkout["email"] == EMAIL
    assert checkout["reference"].startswith("web:sub:")
    # offene Zahlungsseite wird weiterverwendet, nichts ist aktiv
    _post(client, "/de/plans", plan="month", terms="1", digital="1")
    assert len(shop.checkouts) == 1 and membership.active(user["id"]) is None


def test_payment_activates_the_abo_and_confirms_once(shop):
    client = _client(shop.site)
    user = _login(shop, client)
    _post(client, "/de/plans", plan="month", terms="1", digital="1")
    shop.complete = True
    service.run_once()       # Tab nach der Zahlung geschlossen
    membership.run_once()
    subscription = membership.active(user["id"])
    assert subscription["plan"] == "month" and subscription["price_cents"] == 1499
    mails = [m for m in shop.site.mails if m[1] == "Dein Abo bei Astrolog"]
    assert len(mails) == 1 and "14.99 €" in mails[0][2] and "/de/kuendigen" in mails[0][2]
    page = _get(client, "/de/plans").get_data(as_text=True)
    assert "verlängert sich am" in page and "Offene Fragen in diesem Monat: 3" in page
    # ein zweites Abo zur selben Zeit gibt es nicht
    _post(client, "/de/plans", plan="all", terms="1", digital="1")
    assert len(shop.checkouts) == 1


def test_month_covers_one_report_all_covers_one_per_service(shop, monkeypatch):
    monkeypatch.setattr(claude_service, "generate_numerology_report", lambda data, blocks: {
        "title": "T", "summary": "S", "key_points": ["K"],
        "texts": {b["id"]: {"translation": "T", "for_you": "F"} for b in blocks}})
    monkeypatch.setattr(pdf_generator, "generate_numerology_pdf", lambda path, *a: open(path, "wb").close())

    def numbers(client):
        response = _post(client, "/de/numerology", name="Lloyd George", birth_date="1990-01-02")
        return response.headers["Location"].rsplit("/", 1)[1]

    for plan, email, second_numbers in (("month", "m@example.org", "drawn"), ("all", "a@example.org", "ready")):
        shop.complete = False
        client = _client(shop.site)
        _subscribe(shop, client, plan, email)
        first, second = _drawn(client), _drawn(client)
        assert "Mit meinem Abo erstellen" in _page(client, first)
        _post(client, f"/de/reading/{first}/redeem")
        assert store.get_reading(first)["status"] == "ready"
        assert "schon genutzt" in _page(client, second)
        _post(client, f"/de/reading/{second}/redeem")
        assert store.get_reading(second)["status"] == "drawn"
        other = numbers(client)
        _post(client, f"/de/reading/{other}/redeem")
        assert store.get_reading(other)["status"] == second_numbers, plan


def test_redeeming_closes_an_open_payment_page(shop):
    client = _client(shop.site)
    _subscribe(shop, client)
    reading_id = _drawn(client)
    _buy(client, reading_id)
    _post(client, f"/de/reading/{reading_id}/redeem")
    assert shop.expired == ["cs_1"] and store.get_reading(reading_id)["status"] == "ready"


def test_nobody_redeems_without_an_abo(shop):
    client = _client(shop.site)
    reading_id = _drawn(client)
    assert _post(client, f"/de/reading/{reading_id}/redeem").status_code == 404
    assert store.get_reading(reading_id)["status"] == "drawn"


def test_abo_questions_are_counted_per_month(shop):
    client = _client(shop.site)
    paid = _paid(shop, client)
    user = _subscribe(shop, client)
    # erst die zwei Fragen des Berichts, dann die drei aus dem Abo
    for _ in range(5):
        assert "ask=" not in _ask(client, paid).headers["Location"]
    assert "error_quota" in _ask(client, paid).headers["Location"]
    assert membership.messages_left(membership.active(user["id"])) == 0

    # neuer Abo-Monat: Stripe wird gefragt und das Kontingent ist wieder da
    subscription = membership.active(user["id"])
    store.update_subscription(subscription["id"], period_end=NOW - 1)
    shop.state.update(period_start=int(time.time()) + 1, period_end=NOW + 60 * 86400)
    assert membership.messages_left(membership.active(user["id"])) == 3


def test_a_report_from_the_abo_uses_abo_questions_only(shop):
    client = _client(shop.site)
    _subscribe(shop, client)
    reading_id = _drawn(client)
    _post(client, f"/de/reading/{reading_id}/redeem")
    assert "Offene Fragen: 3" in _page(client, reading_id)


def test_cancel_and_resume_in_the_account(shop):
    client = _client(shop.site)
    user = _subscribe(shop, client)
    _post(client, "/de/plans/cancel")
    assert shop.cancels == [("sub_1", True)]
    assert "Kündigung zurücknehmen" in _get(client, "/de/plans").get_data(as_text=True)
    assert membership.active(user["id"])          # bis zum Ende des Monats nutzbar
    _post(client, "/de/plans/resume")
    assert shop.cancels[-1] == ("sub_1", False)


def test_cancel_button_works_without_signing_in(shop):
    _subscribe(shop, _client(shop.site))
    visitor = _client(shop.site)
    assert "Jetzt kündigen" in _get(visitor, "/de/kuendigen").get_data(as_text=True)
    assert 'href="/de/kuendigen"' in _get(visitor, "/de/tarot").get_data(as_text=True)

    before = len(shop.site.mails)
    known = _post(visitor, "/de/kuendigen", name="Alex Muster", email=EMAIL, kind="ordinary").get_data(as_text=True)
    assert shop.cancels == [("sub_1", True)]
    mails = shop.site.mails[before:]
    assert [m[0] for m in mails] == [EMAIL, "shop@example.org"] and "endet am" in mails[0][2]

    unknown = _post(visitor, "/de/kuendigen", name="X", email="wer@example.org").get_data(as_text=True)
    assert "Kündigung ist eingegangen" in known and "Kündigung ist eingegangen" in unknown
    # die Erklärung mit Zeitpunkt zum Speichern, ohne Auskunft über den Vertrag
    assert "Name: Alex Muster" in known and "Eingegangen: " in known and "endet am" not in known
    assert len(shop.cancels) == 1 and "Wir prüfen" in shop.site.mails[-1][2]


def test_an_ended_abo_gives_nothing(shop):
    client = _client(shop.site)
    user = _subscribe(shop, client)
    store.update_subscription(membership.active(user["id"])["id"], checked_at=0)
    shop.state.update(status="canceled")
    assert membership.active(user["id"]) is None
    reading_id = _drawn(client)
    assert "Mit meinem Abo" not in _page(client, reading_id)


def test_deleting_the_account_stops_the_payments_first(shop, monkeypatch):
    client = _client(shop.site)
    user = _subscribe(shop, client)

    def fail(sid):
        raise RuntimeError("Stripe nicht erreichbar")

    monkeypatch.setattr(stripe_service, "cancel_subscription", fail)
    assert _post(client, "/de/delete", confirm="1").status_code == 502
    assert store.get_user(user["id"])
    monkeypatch.setattr(stripe_service, "cancel_subscription", lambda sid: shop.ended.append(sid))
    _post(client, "/de/delete", confirm="1")
    assert shop.ended == ["sub_1"] and store.get_user(user["id"]) is None
    assert store.subscriptions_of(user["id"]) == []


def test_export_contains_questions_and_abo(shop):
    client = _client(shop.site)
    _subscribe(shop, client, email="kunde@example.org")
    reading_id = _paid(shop, client)
    _ask(client, reading_id)
    data = json.loads(_get(client, "/de/export").get_data(as_text=True))
    assert data["subscriptions"][0]["plan"] == "month"
    assert [q["role"] for q in data["readings"][0]["questions"]] == ["user", "assistant"]


def test_operator_grants_access_without_payment(shop, monkeypatch):
    monkeypatch.setattr(Config, "WEB_SALES_ENABLED", False)
    link = grant.grant("Felix@Example.org", "all", 30)
    client = _client(shop.site)
    assert _post(client, link.removeprefix("https://astro.example")).headers["Location"] == "/de/plans"
    page = _get(client, "/de/plans").get_data(as_text=True)
    assert "Läuft bis" in page and "Zahlungspflichtig" not in page and "plans/cancel" not in page
    reading_id = _drawn(client)
    _post(client, f"/de/reading/{reading_id}/redeem")
    assert store.get_reading(reading_id)["status"] == "ready"

    store.update_subscription(1, period_end=NOW - 1)
    assert membership.active(store.find_user("felix@example.org")["id"]) is None
    with pytest.raises(ValueError):
        grant.grant("felix@example.org", "gratis", 30)


def test_without_price_or_sales_nothing_is_sold(shop, monkeypatch):
    monkeypatch.setattr(Config, "SUB_ALL_PRICE_EUR", "")
    client = _client(shop.site)
    _login(shop, client)
    page = _get(client, "/de/plans").get_data(as_text=True)
    assert page.count('name="plan"') == 1 and "Noch nicht buchbar" in page
    assert _post(client, "/de/plans", plan="all", terms="1", digital="1").status_code == 404
    monkeypatch.setattr(Config, "WEB_SALES_ENABLED", False)
    assert _post(client, "/de/plans", plan="month", terms="1", digital="1").status_code == 404
    assert not shop.checkouts


def test_new_pages_exist_in_four_languages(shop):
    client = _client(shop.site)
    for lang in ("de", "ru", "uk", "en"):
        for path in ("plans", "kuendigen", "agb", "datenschutz"):
            assert _get(client, f"/{lang}/{path}").status_code == 200, (lang, path)


@pytest.mark.parametrize("on_items", [False, True])
def test_stripe_period_is_read_from_both_api_shapes(monkeypatch, on_items):
    import stripe

    period = {"current_period_start": 100, "current_period_end": 200}
    data = {"status": "active", "cancel_at_period_end": False, "items": {"data": [period if on_items else {}]}}
    if not on_items:
        data.update(period)
    monkeypatch.setattr(stripe.Subscription, "retrieve", lambda sid: stripe.StripeObject.construct_from(data, "k"))
    assert stripe_service.get_subscription("sub_1") == {
        "status": "active", "period_start": 100, "period_end": 200, "cancel_at_end": False}


def test_grant_does_not_cover_a_paid_abo(shop):
    _subscribe(shop, _client(shop.site))
    with pytest.raises(ValueError):
        grant.grant(EMAIL, "all", 30)


def test_abo_already_ended_at_stripe_does_not_block_deleting(shop, monkeypatch):
    client = _client(shop.site)
    user = _subscribe(shop, client)
    shop.state.update(status="canceled")

    def fail(sid):
        raise RuntimeError("schon beendet")

    monkeypatch.setattr(stripe_service, "cancel_subscription", fail)
    _post(client, "/de/delete", confirm="1")
    assert store.get_user(user["id"]) is None


def test_consultation_rules_fix_the_emergency_numbers():
    rules = claude_service._CONSULT_RULES
    assert "112" in rules and "0800 111 0 111" in rules and "KEINE" in rules
