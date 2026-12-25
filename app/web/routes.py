"""
Seiten der Website. Eine Legung sieht nur, wer sie in diesem Browser angelegt
hat oder im zugehörigen Konto angemeldet ist. Eine beim Bezahlen eingetippte
E-Mail-Adresse meldet NICHT an — dafür gibt es nur den Link per E-Mail.
"""
import glob
import hashlib
import hmac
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
from app.services import tarot
from app.web import horoscope, i18n, jyotish, mail, numerology, service, store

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


def _remember(reading_id: str) -> None:
    ids = [i for i in session.get("readings", []) if i != reading_id] + [reading_id]
    session["readings"] = ids[-KEPT_IN_BROWSER:]
    session.permanent = True


def _price(lang: str, product: str = "tarot") -> str:
    value = f"{service.price_cents(product) / 100:.2f}"
    return value if lang == "en" else value.replace(".", ",")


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
    return render_template("home.html", quote=fool["meaning"], fool_name=i18n.card_name("major_00", lang))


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
        store.update_reading(reading_id, data=data, lang=lang, teaser=None)
    else:
        reading_id = store.create_horoscope(lang, kind, data)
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
        return _number_form(existing["id"], horoscope.data_of(existing)) if existing else _number_form("", {})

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
        store.update_reading(reading_id, data=data, lang=lang, teaser=None)
    else:
        if not store.hit(f"new:{_visitor()}", 30):
            return again("error_limit", 429)
        reading_id = store.create_horoscope(lang, numerology.SERVICE, data)
    _remember(reading_id)
    return redirect(url_for("web.reading", lang=lang, reading_id=reading_id), code=303)


# --- Legung -------------------------------------------------------------------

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
        store.update_reading(reading["id"], deck=deck, question=question, lang=lang)
        reading_id = reading["id"]
    else:
        if not store.hit(f"new:{_visitor()}", 30):
            return _table_error(lang, "error_limit", 429)
        reading_id = store.create_reading(lang, question, deck)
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
        store.update_reading(reading["id"], spread=json.dumps(drawn), deck=None)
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
    if item["status"] == "drawn" and item["lang"] != lang:
        store.update_reading(reading_id, lang=lang, teaser=None)
        item = store.get_reading(reading_id)
    result = json.loads(item["interpretation"]) if item["interpretation"] else None
    if item["service"] == horoscope.JYOTISH:
        book = jyotish.present(result or jyotish.analyze(item), lang)
        return render_template(
            "jyotish.html", reading=item, view=horoscope.view(item, lang), book=book, ready=bool(result),
            timeline=jyotish.timeline(item, (result or {}).get("today") or date.today().isoformat()),
            price=_price(lang, item["service"]), sales_open=service.sales_open(),
            error=request.args.get("error", ""),
        )
    if item["service"] == numerology.SERVICE:
        return render_template(
            "numerology.html", reading=item, person=horoscope.data_of(item),
            born=horoscope.birth_day(horoscope.data_of(item)),
            book=numerology.present(result or numerology.analyze(item), lang), ready=bool(result),
            free_quotes=numerology.FREE_QUOTES, price=_price(lang, item["service"]),
            sales_open=service.sales_open(), error=request.args.get("error", ""),
        )
    if item["service"] == horoscope.SERVICE:
        title, report = horoscope.report_parts(result["markdown"]) if result else ("", None)
        return render_template(
            "horoscope.html", reading=item, view=horoscope.view(item, lang), title=title, report=report,
            price=_price(lang, item["service"]), sales_open=service.sales_open(),
            error=request.args.get("error", ""),
        )
    return render_template(
        "reading.html", reading=item, cards=_cards(item, lang), result=result,
        price=_price(lang), sales_open=service.sales_open(), deal=request.args.get("deal") == "1",
        error=request.args.get("error", ""), about=i18n.t(item["lang"], "pdf_about"),
    )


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
    hashed = hashlib.sha256(email.encode()).hexdigest()[:24]
    if not (store.hit(f"mail:{_visitor()}", 5) and store.hit(f"mail:{hashed}", 3)):
        return _cabinet(lang, notice="error_limit"), 429

    dev_link = ""
    # Nur an bekannte Adressen, aber immer dieselbe Antwort
    if store.find_user(email):
        token = store.create_login_token(email)
        link = url_for("web.login", lang=lang, token=token)
        if mail.is_configured():
            try:
                mail.send(email, i18n.t(lang, "mail_login_subject"),
                          i18n.t(lang, "mail_login_body").format(link=Config.WEB_BASE_URL + link))
            except Exception:
                logger.exception("Login-Mail konnte nicht gesendet werden")
        elif Config.WEB_DEV_MODE and request.host.split(":")[0] in ("localhost", "127.0.0.1"):
            dev_link = link
    return _cabinet(lang, notice="link_sent", dev_link=dev_link)


@web.route(f"/{LANG}/login/<token>", methods=["GET", "POST"])
def login(lang, token):
    # Erst der Klick auf den Knopf verbraucht den Link: Mail-Scanner rufen Links auf.
    if request.method == "POST" and _csrf_ok():
        email = store.consume_login_token(token)
        if email:
            session["user"] = store.user_for_email(email, lang)
            session.permanent = True
            return redirect(url_for("web.cabinet", lang=lang), code=303)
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
    response = jsonify({"email": user["email"], "created_at": user["created_at"], "readings": readings})
    response.headers["Content-Disposition"] = "attachment; filename=astrolog-data.json"
    return response


@web.post(f"/{LANG}/delete")
def delete_account(lang):
    if not _csrf_ok() or not session.get("user") or not request.form.get("confirm"):
        return redirect(url_for("web.cabinet", lang=lang), code=303)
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
    ), code


def _confirm_withdrawal(lang: str, name: str, email: str, reference: str) -> None:
    """Eingangsbestätigung an den Kunden und Kopie an den Anbieter. Der Widerruf
    ist auch dann gespeichert, wenn die Mail scheitert."""
    logger.warning("Widerruf eingegangen (siehe Tabelle web_withdrawals)")
    if not mail.is_configured():
        return
    when = datetime.now(ZoneInfo("Europe/Berlin")).strftime("%d.%m.%Y %H:%M")
    body = i18n.t(lang, "mail_withdraw_body").format(name=name, reference=reference or "-", when=when)
    for recipient in (email, Config.MAIL_FROM):
        try:
            mail.send(recipient, i18n.t(lang, "mail_withdraw_subject"), body)
        except Exception:
            logger.exception("Widerrufsbestätigung konnte nicht gesendet werden")
