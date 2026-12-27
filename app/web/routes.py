"""
Seiten der Website. Eine Legung sieht nur, wer sie in diesem Browser angelegt
hat oder im zugehörigen Konto angemeldet ist. Eine beim Bezahlen eingetippte
E-Mail-Adresse meldet NICHT an — dafür gibt es nur den Link per E-Mail.
"""
import glob
import hashlib
import hmac
import io
import ipaddress
import json
import logging
import os
import re
import secrets
from datetime import date, datetime
from zoneinfo import ZoneInfo

from flask import (
    Blueprint, abort, jsonify, redirect, render_template, request, send_file, send_from_directory, session, url_for,
)

from app.config import Config
from app.services import gift, tarot
from app.web import consult, horoscope, i18n, jyotish, mail, membership, numerology, service, showcase, store

logger = logging.getLogger(__name__)
web = Blueprint("web", __name__)

LANG = "<any(de,ru,uk,en):lang>"
EMAIL = re.compile(r"^[^@\s,;<>]+@[^@\s,;<>]+\.[^@\s,;<>]{2,}$")
QUESTION_LENGTH = (10, 300)
# https://www.cloudflare.com/ips/ — nur von dort darf CF-Connecting-IP gelten
CLOUDFLARE_NETWORKS = tuple(ipaddress.ip_network(net) for net in (
    "173.245.48.0/20 103.21.244.0/22 103.22.200.0/22 103.31.4.0/22 141.101.64.0/18 108.162.192.0/18 "
    "190.93.240.0/20 188.114.96.0/20 197.234.240.0/22 198.41.128.0/17 162.158.0.0/15 104.16.0.0/13 "
    "104.24.0.0/14 172.64.0.0/13 131.0.72.0/22 2400:cb00::/32 2606:4700::/32 2803:f800::/32 "
    "2405:b500::/32 2405:8100::/32 2a06:98c0::/29 2c0f:f248::/32"
).split())
KEPT_IN_BROWSER = 20
LEGAL_PAGES = ("impressum", "datenschutz", "agb", "widerruf")
# nur diese Meldungen kommen aus der Adresszeile auf die Seite
ASK_ERRORS = ("error_session", "error_ask", "error_limit", "error_quota", "error_ask_failed")


# --- Hilfen ---------------------------------------------------------------

def _csrf_token() -> str:
    if "csrf" not in session:
        session["csrf"] = secrets.token_urlsafe(24)
    return session["csrf"]


def _csrf_ok() -> bool:
    sent = request.headers.get("X-CSRF-Token") or request.form.get("csrf", "")
    return bool(session.get("csrf")) and hmac.compare_digest(sent.encode(), session["csrf"].encode())


def _client_ip() -> str:
    """Hinter dem Cloudflare-Proxy steht der Besucher in CF-Connecting-IP. Der
    Kopf zählt nur, wenn die Verbindung wirklich von Cloudflare kommt — sonst
    könnte ihn jeder selbst setzen und die Tageslimits umgehen."""
    peer = request.remote_addr or ""
    claimed = request.headers.get("CF-Connecting-IP", "").strip()
    try:
        address = ipaddress.ip_address(peer)
    except ValueError:
        return peer
    return claimed if claimed and any(address in net for net in CLOUDFLARE_NETWORKS) else peer


def _visitor() -> str:
    """Kennung für Tageslimits, ohne die IP-Adresse zu speichern."""
    return hashlib.sha256(f"{Config.SECRET_KEY}{_client_ip()}".encode()).hexdigest()[:24]


def _wants_json() -> bool:
    return request.accept_mimetypes.best == "application/json"


def _own(reading: dict | None) -> bool:
    if not reading:
        return False
    return reading["id"] in session.get("readings", []) or (
        session.get("user") is not None and reading["user_id"] == session["user"]
    )


def _reading_or_404(reading_id: str) -> dict:
    reading = store.get_reading(reading_id)
    if not _own(reading):
        abort(404)
    return reading


def _result_lang(lang: str) -> str | None:
    """Gewählte Sprache des Ergebnisses (Feld result_lang); None = folgt der Sprache der Seite."""
    chosen = request.form.get("result_lang", "")
    return chosen if chosen in i18n.LANGUAGES and chosen != lang else None


def _remember(reading_id: str) -> None:
    ids = [i for i in session.get("readings", []) if i != reading_id] + [reading_id]
    session["readings"] = ids[-KEPT_IN_BROWSER:]
    session.permanent = True


def _moment(timestamp: int) -> str:
    return datetime.fromtimestamp(timestamp, ZoneInfo("Europe/Berlin")).strftime("%d.%m.%Y %H:%M")


def _money(lang: str, cents: int) -> str:
    value = f"{cents / 100:.2f}"
    return value if lang == "en" else value.replace(".", ",")


def _price(lang: str, product: str = "tarot") -> str:
    return _money(lang, service.price_cents(product))


def _cards(reading: dict, lang: str) -> list[dict]:
    return [
        {**card, "label": i18n.card_name(card["card_id"], lang), "place": i18n.position_name(card["number"], lang)}
        for card in service.spread_of(reading)
    ]


# app_context_processor: auch die "nicht gefunden"-Seite braucht die Texte
@web.app_context_processor
def _common():
    first = request.path.split("/")[1]
    lang = first if first in i18n.LANGUAGES else i18n.DEFAULT_LANGUAGE
    rest = request.path.split("/", 2)[2] if request.path.count("/") >= 2 else ""
    return {
        "lang": lang,
        "t": lambda key: i18n.t(lang, key),
        "languages": i18n.LANGUAGE_LABELS,
        "path_in": lambda other: f"/{other}/{rest}",
        "csrf_token": _csrf_token,
        "bot_url": f"https://t.me/{Config.TELEGRAM_BOT_USERNAME}" if Config.TELEGRAM_BOT_USERNAME else "",
    }


# --- Allgemein --------------------------------------------------------------

@web.get("/")
def root():
    lang = request.accept_languages.best_match(i18n.LANGUAGES) or i18n.DEFAULT_LANGUAGE
    return redirect(url_for("web.home", lang=lang))


@web.get("/health")
def health():
    return {"status": "ok"}


@web.get("/cards/<card_id>.jpg")
def card_image(card_id):
    if card_id not in tarot.card_ids():
        abort(404)
    return send_from_directory(tarot.IMAGE_DIR, f"{card_id}.jpg", max_age=86400 * 30)


@web.get("/fonts/garamond.otf")
def font():
    """EB Garamond aus dem Debian-Paket des Images; lokal ohne Paket: 404."""
    found = sorted(glob.glob("/usr/share/fonts/**/EBGaramond12-Regular.otf", recursive=True))
    if not found:
        abort(404)
    return send_file(found[0], mimetype="font/otf", max_age=86400 * 30)


@web.get(f"/{LANG}/")
def home(lang):
    fool = tarot.spread([["major_00", False]])[0]
    return render_template("home.html", quote=fool["meaning"], fool_name=i18n.card_name("major_00", lang),
                           art=showcase.art())


# --- Horoskop -----------------------------------------------------------------

def _editable(reading_id: str, kind: str) -> dict | None:
    """Das eigene, noch nicht bezahlte Horoskop — seine Angaben darf man ändern."""
    reading = store.get_reading(reading_id)
    if _own(reading) and reading["service"] == kind and reading["status"] == "drawn":
        return reading
    return None


def _birth_form(kind: str, reading_id: str, values, error: str = "", status: int = 200):
    return render_template(
        "birth.html", kind=kind, r=reading_id, values=values, error=error,
        frame=horoscope.drawing({}), today=date.today().isoformat(),
    ), status


@web.route(f"/{LANG}/lalkitab", methods=["GET", "POST"], endpoint="lalkitab")
def _lalkitab_page(lang):
    return _birth_page(lang, horoscope.SERVICE)


@web.route(f"/{LANG}/jyotish", methods=["GET", "POST"], endpoint="jyotish")
def _jyotish_page(lang):
    return _birth_page(lang, horoscope.JYOTISH)


def _birth_page(lang: str, kind: str):
    if request.method == "GET":
        existing = _editable(request.args.get("r", ""), kind)
        if not existing:
            return _birth_form(kind, "", {})
        data = horoscope.data_of(existing)
        unknown = data["birth_time"] == "unbekannt"
        return _birth_form(kind, existing["id"], {
            "birth_date": data["birth_date"], "birth_time": "" if unknown else data["birth_time"],
            "time_unknown": unknown, "birth_place": data["typed_place"],
            "result_lang": existing.get("result_lang") or "",
        })

    reading_id = request.form.get("r", "")

    def again(key: str, status: int):
        return _birth_form(kind, reading_id, request.form, key, status)

    if not _csrf_ok():
        return again("error_session", 400)
    try:
        fields = horoscope.check_input(request.form, time_required=kind == horoscope.JYOTISH)
        # Jede Eingabe löst eine Ortssuche bei Nominatim aus
        if not (store.hit(f"birth:{_visitor()}", 20) and store.hit("birth:all", 500)):
            return again("error_limit", 429)
        data = json.dumps(horoscope.prepare(fields), ensure_ascii=False)
        if kind == horoscope.JYOTISH:
            jyotish.analyze({"data": data})
    except horoscope.InputError as error:
        return again(error.args[0], 422)
    except ValueError:
        # Geburt so lange her, dass der 120-Jahres-Zyklus vorbei ist
        return again("error_birth_date", 422)

    if _editable(reading_id, kind):
        store.update_reading(reading_id, data=data, lang=lang, teaser=None, result_lang=_result_lang(lang))
    else:
        reading_id = store.create_horoscope(lang, kind, data)
        store.update_reading(reading_id, result_lang=_result_lang(lang))
    _remember(reading_id)
    return redirect(url_for("web.reading", lang=lang, reading_id=reading_id), code=303)


# --- Zahlen -------------------------------------------------------------------

def _number_form(reading_id: str, values, error: str = "", status: int = 200):
    return render_template(
        "numerology_form.html", r=reading_id, values=values, error=error,
        alphabet=numerology.alphabet(), today=date.today().isoformat(),
    ), status


@web.route(f"/{LANG}/numerology", methods=["GET", "POST"], endpoint="numerology")
def _numerology_page(lang):
    if request.method == "GET":
        existing = _editable(request.args.get("r", ""), numerology.SERVICE)
        if not existing:
            return _number_form("", {})
        return _number_form(existing["id"], {**horoscope.data_of(existing), "result_lang": existing.get("result_lang") or ""})

    reading_id = request.form.get("r", "")

    def again(key: str, status: int):
        return _number_form(reading_id, request.form, key, status)

    if not _csrf_ok():
        return again("error_session", 400)
    try:
        data = json.dumps(numerology.check_input(request.form), ensure_ascii=False)
    except horoscope.InputError as error:
        return again(error.args[0], 422)

    if _editable(reading_id, numerology.SERVICE):
        store.update_reading(reading_id, data=data, lang=lang, teaser=None, result_lang=_result_lang(lang))
    else:
        if not store.hit(f"new:{_visitor()}", 30):
            return again("error_limit", 429)
        reading_id = store.create_horoscope(lang, numerology.SERVICE, data)
        store.update_reading(reading_id, result_lang=_result_lang(lang))
    _remember(reading_id)
    return redirect(url_for("web.reading", lang=lang, reading_id=reading_id), code=303)


# --- Legung -------------------------------------------------------------------

def _chat(reading: dict) -> dict | None:
    """Rückfragen gibt es zu fertigen Berichten."""
    if reading["status"] != "ready":
        return None
    error = request.args.get("ask", "")
    left = consult.left(reading, session.get("user"))
    return {
        "messages": store.messages_of(reading["id"]),
        "left": left["total"], "expired": left["expired"],
        "until": _moment(left["until"]) if left["until"] else "",
        "error": error if error in ASK_ERRORS else "",
        "draft": session.pop("draft", "") if error else "",
    }


def _free_account() -> dict | None:
    """Angemeldetes Konto aus FREE_CONTACTS. Nur die Anmeldung zählt, nie eine eingetippte Adresse."""
    user = store.get_user(session["user"]) if session.get("user") else None
    return user if user and user["email"].lower() in Config.FREE_CONTACTS else None


def _member(reading: dict) -> dict:
    """Ob diese Legung ohne Einzelzahlung erstellt werden kann."""
    if reading["status"] not in ("drawn", "awaiting_payment"):
        return {}
    if _free_account():
        return {"redeem": True, "free": True}
    subscription = membership.active(session.get("user"))
    if not subscription or not membership.includes_readings(subscription, reading["service"]):
        return {}
    redeemable = membership.can_redeem(subscription, reading["service"])
    return {"redeem": redeemable, "used": not redeemable}


@web.get(f"/{LANG}/tarot")
def table(lang):
    reading = store.get_reading(request.args.get("r", ""))
    if not (_own(reading) and reading["status"] == "shuffled"):
        reading = None
    return render_template("tarot.html", reading=reading, error=request.args.get("error", ""))


def _table_error(lang: str, key: str, status: int):
    if _wants_json():
        return jsonify({"error": i18n.t(lang, key)}), status
    return render_template("tarot.html", reading=None, error=key,
                           question=request.form.get("question", "")[:QUESTION_LENGTH[1]]), status


@web.post(f"/{LANG}/tarot/shuffle")
def shuffle(lang):
    if not _csrf_ok():
        return _table_error(lang, "error_session", 400)
    question = " ".join(request.form.get("question", "").split())
    if not QUESTION_LENGTH[0] <= len(question) <= QUESTION_LENGTH[1]:
        return _table_error(lang, "error_question", 422)

    deck = json.dumps(tarot.shuffle_deck())
    reading = store.get_reading(request.form.get("r", ""))
    if _own(reading) and reading["status"] == "shuffled":
        store.update_reading(reading["id"], deck=deck, question=question, lang=lang, result_lang=_result_lang(lang))
        reading_id = reading["id"]
    else:
        if not store.hit(f"new:{_visitor()}", 30):
            return _table_error(lang, "error_limit", 429)
        reading_id = store.create_reading(lang, question, deck)
        store.update_reading(reading_id, result_lang=_result_lang(lang))
    _remember(reading_id)

    if _wants_json():
        return jsonify({"reading": reading_id, "note": i18n.t(lang, "shuffled_note")})
    return redirect(url_for("web.table", lang=lang, r=reading_id), code=303)


@web.post(f"/{LANG}/tarot/draw")
def draw(lang):
    if not _csrf_ok():
        return _table_error(lang, "error_session", 400)
    reading = _reading_or_404(request.form.get("r", ""))
    if reading["status"] == "shuffled" and store.move(reading["id"], "shuffled", "drawn"):
        drawn = json.loads(reading["deck"])[:tarot.SPREAD_SIZE]
        store.update_reading(reading["id"], spread=json.dumps(drawn), deck=None, result_lang=_result_lang(lang))
    return redirect(url_for("web.reading", lang=lang, reading_id=reading["id"], deal=1), code=303)


@web.get(f"/{LANG}/reading/<reading_id>")
def reading(lang, reading_id):
    item = _reading_or_404(reading_id)
    if item["status"] == "shuffled":
        return redirect(url_for("web.table", lang=lang, r=reading_id))
    if item["status"] == "awaiting_payment":
        try:
            service.check_payment(item)
        except Exception:
            logger.exception("Stripe-Statusabfrage fehlgeschlagen für %s", reading_id)
        item = store.get_reading(reading_id)
    # Sprache vor der Zahlung gewechselt: Kostprobe und Bericht in der neuen Sprache
    if item["status"] == "drawn" and item["lang"] != lang and not item.get("result_lang"):
        store.update_reading(reading_id, lang=lang, teaser=None)
        item = store.get_reading(reading_id)
    result = json.loads(item["interpretation"]) if item["interpretation"] else None
    days, questions = consult.window(item["service"])
    extra = {"chat": _chat(item), "member": _member(item), "included": {"days": days, "questions": questions},
             "gift_error": _gift_error(),
             "gift_action": url_for("web.reading_gift", lang=lang, reading_id=item["id"])}
    if item["service"] == horoscope.JYOTISH:
        book = jyotish.present(result or jyotish.analyze(item), lang)
        return render_template(
            "jyotish.html", reading=item, view=horoscope.view(item, lang), book=book, ready=bool(result),
            timeline=jyotish.timeline(item, (result or {}).get("today") or date.today().isoformat()),
            price=_price(lang, item["service"]), sales_open=service.sales_open(),
            error=request.args.get("error", ""), **extra,
        )
    if item["service"] == numerology.SERVICE:
        return render_template(
            "numerology.html", reading=item, person=horoscope.data_of(item),
            born=horoscope.birth_day(horoscope.data_of(item)),
            book=numerology.present(result or numerology.analyze(item), lang), ready=bool(result),
            free_quotes=numerology.FREE_QUOTES, price=_price(lang, item["service"]),
            sales_open=service.sales_open(), error=request.args.get("error", ""), **extra,
        )
    if item["service"] == horoscope.SERVICE:
        title, report = horoscope.report_parts(result["markdown"]) if result else ("", None)
        return render_template(
            "horoscope.html", reading=item, view=horoscope.view(item, lang), title=title, report=report,
            price=_price(lang, item["service"]), sales_open=service.sales_open(),
            error=request.args.get("error", ""), **extra,
        )
    return render_template(
        "reading.html", reading=item, cards=_cards(item, lang), result=result,
        price=_price(lang), sales_open=service.sales_open(), deal=request.args.get("deal") == "1",
        error=request.args.get("error", ""), about=i18n.t(item["lang"], "pdf_about"),
        overview=tarot.overview_parts(result) if result else [], chapters=tarot.CHAPTERS, **extra,
    )


@web.post(f"/{LANG}/reading/<reading_id>/ask")
def ask(lang, reading_id):
    item = _reading_or_404(reading_id)
    if item["status"] != "ready":
        abort(404)
    question = request.form.get("question", "").strip()

    def back(error=""):
        if error:
            session["draft"] = question[:consult.QUESTION_LENGTH[1]]
        page = url_for("web.reading", lang=lang, reading_id=reading_id, ask=error or None, _anchor="consult")
        return redirect(page, code=303)

    if not _csrf_ok():
        return back("error_session")
    if not consult.QUESTION_LENGTH[0] <= len(question) <= consult.QUESTION_LENGTH[1]:
        return back("error_ask")
    if not (store.hit(f"ask:{_visitor()}", 60) and store.hit("ask:all", Config.CONSULT_PER_DAY)):
        return back("error_limit")
    try:
        consult.ask(item, session.get("user"), question)
    except consult.NoQuota:
        return back("error_quota")
    except Exception:
        logger.exception("Rückfrage zur Legung %s fehlgeschlagen", reading_id)
        return back("error_ask_failed")
    return back()


@web.post(f"/{LANG}/reading/<reading_id>/redeem")
def redeem(lang, reading_id):
    if not _csrf_ok():
        abort(400)
    item = _reading_or_404(reading_id)
    free = _free_account()
    subscription = membership.active(session.get("user"))
    # erst prüfen: sonst würde eine offene Zahlungsseite geschlossen, ohne dass das Abo zahlt
    if not free and (not subscription or not membership.can_redeem(subscription, item["service"])):
        if subscription and membership.includes_readings(subscription, item["service"]):
            return redirect(url_for("web.reading", lang=lang, reading_id=reading_id), code=303)
        abort(404)

    def back(error=""):
        return redirect(url_for("web.reading", lang=lang, reading_id=reading_id, error=error or None), code=303)

    try:
        if item["status"] == "awaiting_payment":
            # Wurde inzwischen bezahlt? Sonst die offene Zahlungsseite schließen,
            # damit nicht doppelt gezahlt wird.
            service.check_payment(item, min_interval=0)
            item = store.get_reading(reading_id)
            if item["status"] == "awaiting_payment":
                from app.services import stripe_service

                if stripe_service.get_session(item["stripe_session_id"]).status == "open":
                    stripe_service.expire_session(item["stripe_session_id"])
                store.move(reading_id, "awaiting_payment", "drawn")
    except Exception:
        logger.exception("Abo-Einlösung für Legung %s: Zahlungsstand unbekannt", reading_id)
        return back("error_payment")
    if not free:
        membership.redeem(reading_id, subscription)
    elif store.move(reading_id, "drawn", "paid"):
        store.update_reading(reading_id, user_id=free["id"])
        service.start_generation(reading_id)
    return back()


@web.post(f"/{LANG}/reading/<reading_id>/teaser")
def teaser(lang, reading_id):
    if not _csrf_ok():
        return jsonify({"error": i18n.t(lang, "error_session")}), 400
    item = _reading_or_404(reading_id)
    if item["status"] not in ("drawn", "awaiting_payment"):
        abort(404)
    if not item["teaser"] and not (
        store.hit(f"teaser:{_visitor()}", Config.WEB_TEASERS_PER_IP_PER_DAY)
        and store.hit("teaser:all", Config.WEB_TEASERS_PER_DAY)
    ):
        return jsonify({"error": i18n.t(lang, "error_limit")}), 429
    try:
        return jsonify({"text": service.teaser(item)})
    except Exception:
        logger.exception("Kostprobe zur Legung %s fehlgeschlagen", reading_id)
        return jsonify({"error": i18n.t(lang, "teaser_unavailable")}), 502


@web.post(f"/{LANG}/reading/<reading_id>/checkout")
def checkout(lang, reading_id):
    if not _csrf_ok():
        abort(400)
    item = _reading_or_404(reading_id)
    if not service.sales_open():
        abort(404)

    def back(error=""):
        return redirect(url_for("web.reading", lang=lang, reading_id=reading_id, error=error or None), code=303)

    email = request.form.get("email", "").strip().lower()
    if not (EMAIL.match(email) and len(email) <= 254):
        return back("error_email")
    if not (request.form.get("terms") and request.form.get("digital")):
        return back("error_consent")
    try:
        service.check_payment(item, min_interval=0)
        item = store.get_reading(reading_id)
        if item["status"] not in ("drawn", "awaiting_payment"):
            return back()
        return redirect(service.start_checkout(item, email), code=303)
    except Exception:
        logger.exception("Checkout für Legung %s fehlgeschlagen", reading_id)
        return back("error_payment")


@web.get(f"/{LANG}/reading/<reading_id>/status")
def status(lang, reading_id):
    item = _reading_or_404(reading_id)
    try:
        service.check_payment(item)
    except Exception:
        logger.exception("Stripe-Statusabfrage fehlgeschlagen für %s", reading_id)
    return jsonify({"status": store.get_reading(reading_id)["status"]})


@web.get(f"/{LANG}/reading/<reading_id>/pdf")
def pdf(lang, reading_id):
    item = _reading_or_404(reading_id)
    path = service.pdf_path(item["id"])
    if item["status"] != "ready" or not os.path.exists(path):
        abort(404)
    name = {
        horoscope.SERVICE: "horoscope.pdf", horoscope.JYOTISH: "jyotish.pdf", numerology.SERVICE: "numbers.pdf",
    }.get(item["service"], "tarot.pdf")
    return send_file(path, mimetype="application/pdf", as_attachment=True, download_name=name)


# --- Geschenk-Ausgabe ------------------------------------------------------

GIFTS_PER_DAY = 20
GIFT_ERRORS = ("name", "session", "limit", "failed")


def _gift_error() -> str:
    error = request.args.get("gift", "")
    return error if error in GIFT_ERRORS else ""


def _gift_file(lang: str, source: str, kind: str, key: str) -> tuple[object, str]:
    """(Antwort mit der Datei, "") oder (None, Fehlerschlüssel)."""
    if not _csrf_ok():
        return None, "session"
    name = gift.clean(request.form.get("name", ""), gift.NAME_LENGTH)
    if not name:
        return None, "name"
    occasion = request.form.get("occasion", "")
    if occasion not in gift.OCCASIONS:
        occasion = "gift"
    # Jede Datei kostet Rechenzeit — Grenze je Bericht und für alle zusammen
    if not (store.hit(f"gift:{key}", GIFTS_PER_DAY) and store.hit("gift:all", 500)):
        return None, "limit"
    try:
        from app.services import pdf_generator

        content = pdf_generator.gift_pdf(
            source, lang, kind, name, occasion,
            gift.clean(request.form.get("greeting", ""), gift.GREETING_LENGTH, lines=True),
            gift.clean(request.form.get("sender", ""), gift.NAME_LENGTH),
        )
    except Exception:
        logger.exception("Geschenk-PDF fehlgeschlagen (%s)", key)
        return None, "failed"
    return send_file(io.BytesIO(content), mimetype="application/pdf", as_attachment=True,
                     download_name="gift.pdf"), ""


@web.post(f"/{LANG}/reading/<reading_id>/gift")
def reading_gift(lang, reading_id):
    item = _reading_or_404(reading_id)
    path = service.pdf_path(item["id"])
    if item["status"] != "ready" or not os.path.exists(path):
        abort(404)
    # Sprache der Legung, nicht der Seite: Deckblatt und Bericht sollen zusammenpassen
    response, error = _gift_file(item["lang"], path, item["service"], item["id"])
    if error:
        return redirect(url_for("web.reading", lang=lang, reading_id=reading_id, gift=error, _anchor="gift"), code=303)
    return response


@web.route(f"/{LANG}/gift/<token>", methods=["GET", "POST"])
def bot_gift(lang, token):
    """Bericht aus dem Bot: wer den Link aus dem Chat hat, darf ihn gestalten."""
    item = gift.find(token)
    if not item:
        abort(404)
    error = _gift_error()
    if request.method == "POST":
        response, failed = _gift_file(item["lang"], gift.report_path(token), item["service"], token)
        if not failed:
            return response
        return redirect(url_for("web.bot_gift", lang=lang, token=token, gift=failed, _anchor="gift"), code=303)
    page = render_template("gift.html", kind=item["service"], gift_error=error,
                           gift_action=url_for("web.bot_gift", lang=lang, token=token))
    return page, {"X-Robots-Tag": "noindex"}


# --- Abos ---------------------------------------------------------------------

def _account() -> dict | None:
    user = store.get_user(session["user"]) if session.get("user") else None
    if session.get("user") and not user:
        session.pop("user")
    return user


def _send_login_link(lang: str, email: str, next_page: str = "") -> str:
    """Schickt den Anmeldelink; im Entwicklungsmodus ohne Mail steht er auf der Seite."""
    link = url_for("web.login", lang=lang, token=store.create_login_token(email), next=next_page or None)
    if mail.is_configured():
        try:
            mail.send(email, i18n.t(lang, "mail_login_subject"),
                      i18n.t(lang, "mail_login_body").format(link=Config.WEB_BASE_URL + link))
        except Exception:
            logger.exception("Login-Mail konnte nicht gesendet werden")
    elif Config.WEB_DEV_MODE and request.host.split(":")[0] in ("localhost", "127.0.0.1"):
        return link
    return ""


def _may_mail(email: str) -> bool:
    hashed = hashlib.sha256(email.encode()).hexdigest()[:24]
    # mit Obergrenze für alle zusammen: sonst sperrt der Mail-Anbieter das Postfach
    return (store.hit(f"mail:{_visitor()}", 5) and store.hit(f"mail:{hashed}", 3)
            and store.hit("mail:all", 200))


def _plans_page(lang: str, notice: str = "", status: int = 200, **more):
    user = _account()
    subscription = membership.current(user["id"]) if user else None

    def day(timestamp: int) -> str:
        return datetime.fromtimestamp(timestamp, ZoneInfo("Europe/Berlin")).strftime("%d.%m.%Y")

    plans = [{
        "key": key,
        "on_sale": membership.on_sale(key),
        "price": _money(lang, membership.price_cents(key)) if membership.price_eur(key) else "",
        "messages": membership.message_limit(key),
    } for key in membership.PLANS]
    singles = []
    for name in ("tarot", numerology.SERVICE, horoscope.JYOTISH, horoscope.SERVICE):
        days, questions = consult.window(name)
        singles.append({"key": name, "price": _price(lang, name), "days": days, "questions": questions})
    return render_template(
        "plans.html", user=user, plans=plans, singles=singles, sales_open=service.sales_open(),
        subscription=subscription, notice=notice,
        until=day(subscription["period_end"]) if subscription else "",
        messages_left=membership.messages_left(subscription) if subscription else 0,
        readings_left=membership.readings_left(subscription) if subscription else {},
        email_login=mail.is_configured() or Config.WEB_DEV_MODE, **more,
    ), status


@web.route(f"/{LANG}/plans", methods=["GET", "POST"])
def plans(lang):
    user = _account()
    if request.method == "GET":
        if user and request.args.get("done"):
            membership.check_pending(user["id"])
        return _plans_page(lang)
    if not _csrf_ok():
        return _plans_page(lang, "error_session", 400)

    if not user:
        # Ein Abo gibt es erst nach bestätigter Adresse: sonst könnte man mit
        # einer fremden Adresse in ein fremdes Konto kaufen.
        email = request.form.get("email", "").strip().lower()
        if not (EMAIL.match(email) and len(email) <= 254):
            return _plans_page(lang, "error_email", 422)
        if not (mail.is_configured() or Config.WEB_DEV_MODE):
            return _plans_page(lang, "email_unavailable", 422)
        if not _may_mail(email):
            return _plans_page(lang, "error_limit", 429)
        return _plans_page(lang, "plans_link_sent", dev_link=_send_login_link(lang, email, "plans"))

    plan = request.form.get("plan", "")
    if plan not in membership.PLANS or not membership.on_sale(plan):
        abort(404)
    if not (request.form.get("terms") and request.form.get("digital")):
        return _plans_page(lang, "error_consent", 422)
    if membership.current(user["id"]):
        return redirect(url_for("web.plans", lang=lang), code=303)
    try:
        return redirect(membership.start_checkout(user, plan, lang), code=303)
    except Exception:
        logger.exception("Abo-Checkout fehlgeschlagen")
        return _plans_page(lang, "error_payment", 502)


@web.post(f"/{LANG}/plans/<any(cancel,resume):action>")
def plan_change(lang, action):
    user = _account()
    if not user or not _csrf_ok():
        return redirect(url_for("web.plans", lang=lang), code=303)
    subscription = membership.current(user["id"])
    if subscription:
        try:
            membership.set_cancel(subscription, action == "cancel")
        except Exception:
            logger.exception("Abo %s: Kündigungsstand konnte nicht geändert werden", subscription["id"])
            return _plans_page(lang, "error_cancel", 502)
    return redirect(url_for("web.plans", lang=lang), code=303)


@web.route(f"/{LANG}/kuendigen", methods=["GET", "POST"])
def cancel_contract(lang):
    """Kündigungsknopf nach § 312k BGB: ohne Anmeldung erreichbar. Gekündigt
    wird zum Ende des bezahlten Zeitraums."""
    receipt, notice, code = "", "", 200
    if request.method == "POST":
        name = request.form.get("name", "").strip()[:120]
        email = request.form.get("email", "").strip().lower()[:254]
        kind = "extraordinary" if request.form.get("kind") == "extraordinary" else "ordinary"
        reason = request.form.get("reason", "").strip()[:500]
        wanted = request.form.get("wanted", "").strip()[:40]
        if not _csrf_ok():
            notice, code = "error_session", 400
        elif not (name and EMAIL.match(email)):
            notice, code = "error_email", 422
        elif not store.hit(f"cancel:{_visitor()}", 5):
            notice, code = "error_limit", 429
        else:
            store.add_cancellation(name, email, kind, reason, wanted)
            receipt = _cancel_and_confirm(lang, name, email, kind, reason, wanted)
    return render_template("cancel.html", receipt=receipt, notice=notice, mail_ready=mail.is_configured()), code


def _cancel_and_confirm(lang: str, name: str, email: str, kind: str, reason: str, wanted: str) -> str:
    """Kündigt die Abos zur Adresse (falls es welche gibt) und bestätigt den Eingang.
    Zurück kommt die Erklärung zum Speichern. Ob es zu der Adresse ein Abo gibt,
    verrät nur die E-Mail, nicht die Seite."""
    logger.warning("Kündigung eingegangen (siehe Tabelle web_cancellations)")
    user = store.find_user(email)
    ends = 0
    if user:
        try:
            ends = membership.cancel_all(user["id"])
        except Exception:
            logger.exception("Kündigung muss von Hand ausgeführt werden (Konto %s)", user["id"])
    when = datetime.now(ZoneInfo("Europe/Berlin")).strftime("%d.%m.%Y %H:%M")

    def text(result: str) -> str:
        return i18n.t(lang, "mail_cancel_body").format(
            name=name, when=when, kind=i18n.t(lang, f"cancel_{kind}"), reason=reason or "-",
            wanted=wanted or i18n.t(lang, "cancel_earliest"), result=result,
        ).strip()

    if not mail.is_configured():
        return text("")
    if ends:
        date = datetime.fromtimestamp(ends, ZoneInfo("Europe/Berlin")).strftime("%d.%m.%Y")
        body = text(i18n.t(lang, "mail_cancel_done").format(date=date))
    else:
        body = text(i18n.t(lang, "mail_cancel_check"))
    for recipient in (email, mail.operator()):
        try:
            mail.send(recipient, i18n.t(lang, "mail_cancel_subject"), body)
        except Exception:
            logger.exception("Kündigungsbestätigung konnte nicht gesendet werden")
    return text("")


# --- Kundenbereich ------------------------------------------------------------

def _cabinet(lang: str, **extra):
    user = store.get_user(session["user"]) if session.get("user") else None
    if session.get("user") and not user:
        session.pop("user")
    readings = store.readings_of(user["id"] if user else None, session.get("readings", []))
    for item in readings:
        item["title"] = item["question"]
        if item["service"] in (*horoscope.SERVICES, numerology.SERVICE):
            day = horoscope.birth_day(horoscope.data_of(item))
            item["title"] = f"{i18n.t(lang, 'service_' + item['service'])} · {day}"
    return render_template(
        "cabinet.html", user=user,
        readings=readings,
        email_login=mail.is_configured() or Config.WEB_DEV_MODE, **extra,
    )


@web.route(f"/{LANG}/cabinet", methods=["GET", "POST"])
def cabinet(lang):
    if request.method == "GET":
        return _cabinet(lang, notice="deleted_note" if request.args.get("deleted") else "")
    if not _csrf_ok():
        return _cabinet(lang, notice="error_session"), 400
    email = request.form.get("email", "").strip().lower()
    if not (EMAIL.match(email) and len(email) <= 254):
        return _cabinet(lang, notice="error_email"), 422
    if not _may_mail(email):
        return _cabinet(lang, notice="error_limit"), 429

    # Nur an bekannte Adressen, aber immer dieselbe Antwort
    dev_link = _send_login_link(lang, email) if store.find_user(email) else ""
    return _cabinet(lang, notice="link_sent", dev_link=dev_link)


@web.route(f"/{LANG}/login/<token>", methods=["GET", "POST"])
def login(lang, token):
    # Erst der Klick auf den Knopf verbraucht den Link: Mail-Scanner rufen Links auf.
    if request.method == "POST" and _csrf_ok():
        email = store.consume_login_token(token)
        if email:
            session["user"] = store.user_for_email(email, lang)
            session.permanent = True
            target = "web.plans" if request.args.get("next") == "plans" else "web.cabinet"
            return redirect(url_for(target, lang=lang), code=303)
    return render_template("login.html", valid=bool(store.peek_login_token(token)))


@web.post(f"/{LANG}/logout")
def logout(lang):
    if _csrf_ok():
        session.clear()
    return redirect(url_for("web.cabinet", lang=lang), code=303)


def _exported(r: dict) -> dict:
    """Ein Eintrag für den Datenexport."""
    entry = {
        "id": r["id"], "service": r["service"], "created_at": r["created_at"], "language": r["lang"],
        "status": r["status"],
        "interpretation": json.loads(r["interpretation"]) if r["interpretation"] else None,
        "price_cents": r["price_cents"], "consent_at": r["consent_at"],
        "questions": [{"role": m["role"], "text": m["text"], "created_at": m["created_at"]}
                      for m in store.messages_of(r["id"])],
    }
    if r["service"] in horoscope.SERVICES:
        data = horoscope.data_of(r)
        entry["birth"] = {key: data[key] for key in ("birth_date", "birth_time", "birth_place")}
    elif r["service"] == numerology.SERVICE:
        data = horoscope.data_of(r)
        entry["birth"] = {key: data[key] for key in ("name", "birth_date")}
    else:
        entry["question"] = r["question"]
        entry["cards"] = [
            {"position": c["position"], "card": c["name"], "reversed": c["reversed"], "book": c["meaning"]}
            for c in service.spread_of(r)
        ]
    return entry


@web.get(f"/{LANG}/export")
def export(lang):
    user = store.get_user(session["user"]) if session.get("user") else None
    if not user:
        abort(404)
    readings = [_exported(r) for r in store.readings_of(user["id"], [])]
    subscriptions = [
        {key: s[key] for key in ("plan", "source", "status", "period_start", "period_end", "cancel_at_end",
                                 "price_cents", "consent_at", "created_at")}
        for s in store.subscriptions_of(user["id"])
    ]
    response = jsonify({"email": user["email"], "created_at": user["created_at"], "readings": readings,
                        "subscriptions": subscriptions})
    response.headers["Content-Disposition"] = "attachment; filename=astrolog-data.json"
    return response


@web.post(f"/{LANG}/delete")
def delete_account(lang):
    if not _csrf_ok() or not session.get("user") or not request.form.get("confirm"):
        return redirect(url_for("web.cabinet", lang=lang), code=303)
    try:
        membership.end_all(session["user"])
    except Exception:
        logger.exception("Konto nicht gelöscht: Abo ließ sich nicht beenden")
        return _cabinet(lang, notice="error_cancel"), 502
    for reading_id in store.delete_user(session["user"]):
        path = service.pdf_path(reading_id)
        if os.path.exists(path):
            os.remove(path)
    session.clear()
    return redirect(url_for("web.cabinet", lang=lang, deleted=1), code=303)


# --- Rechtliches -----------------------------------------------------------------

@web.route(f"/{LANG}/<any(impressum,datenschutz,agb,widerruf):page>", methods=["GET", "POST"])
def legal(lang, page):
    done, notice, code = False, "", 200
    if request.method == "POST":
        if page != "widerruf":
            abort(405)
        name = request.form.get("name", "").strip()[:120]
        email = request.form.get("email", "").strip().lower()[:254]
        reference = request.form.get("reference", "").strip()[:200]
        if not _csrf_ok():
            notice, code = "error_session", 400
        elif not (name and EMAIL.match(email)):
            notice, code = "error_email", 422
        elif not store.hit(f"withdraw:{_visitor()}", 5):
            notice, code = "error_limit", 429
        else:
            store.add_withdrawal(name, email, reference)
            _confirm_withdrawal(lang, name, email, reference)
            done = True
    return render_template(
        f"legal_{page}.html", done=done, notice=notice,
        operator=Config.LEGAL_OPERATOR, tax_note=Config.LEGAL_TAX_NOTE, mail_ready=mail.is_configured(), draft=not Config.WEB_SALES_ENABLED, price=_price(lang),
        horoscope_price=_price(lang, horoscope.SERVICE), numerology_price=_price(lang, numerology.SERVICE),
        tarot_chat=consult.window("tarot"), report_chat=consult.window(numerology.SERVICE),
        plans=[{"key": key, "name": i18n.t("de", f"plan_{key}"), "messages": membership.message_limit(key),
                "price": _money(lang, membership.price_cents(key)) if membership.price_eur(key) else ""}
               for key in membership.PLANS],
    ), code


def _confirm_withdrawal(lang: str, name: str, email: str, reference: str) -> None:
    """Eingangsbestätigung an den Kunden und Kopie an den Anbieter. Der Widerruf
    ist auch dann gespeichert, wenn die Mail scheitert."""
    logger.warning("Widerruf eingegangen (siehe Tabelle web_withdrawals)")
    if not mail.is_configured():
        return
    when = datetime.now(ZoneInfo("Europe/Berlin")).strftime("%d.%m.%Y %H:%M")
    body = i18n.t(lang, "mail_withdraw_body").format(name=name, reference=reference or "-", when=when)
    for recipient in (email, mail.operator()):
        try:
            mail.send(recipient, i18n.t(lang, "mail_withdraw_subject"), body)
        except Exception:
            logger.exception("Widerrufsbestätigung konnte nicht gesendet werden")
