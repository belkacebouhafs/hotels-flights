import os
import re
from datetime import date
from decimal import Decimal

import httpx
import stripe
from flask import Flask, abort, flash, redirect, render_template, request, session, url_for
from flask_wtf.csrf import CSRFProtect
from psycopg.types.json import Jsonb
from werkzeug.middleware.proxy_fix import ProxyFix

from services import api, db, finalize

app = Flask(__name__)
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1)
app.config.update(SECRET_KEY=os.environ["SECRET_KEY"], SESSION_COOKIE_SAMESITE="Lax", SESSION_COOKIE_NAME="embarq_session")
csrf = CSRFProtect(app)
BASE = os.environ.get("BASE_URL", "http://localhost:5000")


@app.get("/")
def index():
    return render_template("index.html", today=date.today().isoformat())


@app.get("/search")
def search():
    a = request.args
    try:
        origin, dest = a["origin"].strip().upper(), a["destination"].strip().upper()
        out = date.fromisoformat(a["out"])
        back = date.fromisoformat(a["back"]) if a.get("back") else None
        n = int(a.get("adults", 1))
        assert re.fullmatch("[A-Z]{3}", origin) and re.fullmatch("[A-Z]{3}", dest)
        assert origin != dest and out >= date.today() and 1 <= n <= 6
        assert back is None or back >= out
    except (KeyError, ValueError, AssertionError):
        flash("Vérifiez les codes aéroport (3 lettres) et les dates.")
        return redirect(url_for("index"))
    slices = [{"origin": origin, "destination": dest, "departure_date": out.isoformat()}]
    if back:
        slices.append({"origin": dest, "destination": origin, "departure_date": back.isoformat()})
    try:
        data = api("POST", "/air/offer_requests", json={"data": {
            "slices": slices, "passengers": [{"type": "adult"}] * n, "cabin_class": "economy"}})
    except httpx.HTTPError:
        flash("La recherche n'a pas abouti. Réessayez dans un instant.")
        return redirect(url_for("index"))
    offers = sorted(data["offers"], key=lambda o: Decimal(o["total_amount"]))[:25]
    return render_template("results.html", offers=offers)


@app.route("/book/<offer_id>", methods=["GET", "POST"])
def book(offer_id):
    if not re.fullmatch(r"off_\w+", offer_id):
        abort(404)
    try:
        offer = api("GET", f"/air/offers/{offer_id}")
    except httpx.HTTPError:
        flash("Cette offre n'est plus disponible. Relancez la recherche.")
        return redirect(url_for("index"))
    if offer.get("passenger_identity_documents_required"):
        flash("Ce vol exige un passeport, non pris en charge dans cette version.")
        return redirect(url_for("index"))
    if request.method == "GET":
        return render_template("passengers.html", offer=offer, today=date.today().isoformat())

    f = request.form
    try:
        email, phone = f["email"].strip(), f["phone"].replace(" ", "").replace("+330", "+33", 1)
        assert "@" in email and re.fullmatch(r"\+\d{8,15}", phone)
        people = []
        for i, p in enumerate(offer["passengers"]):
            born = date(int(f[f"year_{i}"]), int(f[f"month_{i}"]), int(f[f"day_{i}"]))
            given, family = f[f"given_{i}"].strip(), f[f"family_{i}"].strip()
            gender = f[f"gender_{i}"]
            assert given and family and gender in ("m", "f")
            assert (date.today() - born).days >= 18 * 365
            people.append((p["id"], "mr" if gender == "m" else "ms", gender, given, family, born))
    except (KeyError, ValueError, AssertionError):
        flash("Vérifiez les champs : adultes uniquement, téléphone au format +33612345678.")
        return render_template("passengers.html", offer=offer, today=date.today().isoformat())

    amount, currency = Decimal(offer["total_amount"]), offer["total_currency"]
    if currency not in ("EUR", "GBP", "USD", "CHF"):
        abort(400, "Devise non prise en charge")
    with db() as c:
        bid = c.execute("""INSERT INTO bookings (offer_id, offer, amount, currency, email, phone)
                           VALUES (%s,%s,%s,%s,%s,%s) RETURNING id""",
                        (offer_id, Jsonb(offer), amount, currency, email, phone)).fetchone()["id"]
        for p in people:
            c.execute("""INSERT INTO passengers (booking_id, duffel_passenger_id, title, gender,
                         given_name, family_name, born_on) VALUES (%s,%s,%s,%s,%s,%s,%s)""", (bid, *p))
    try:
        pay = stripe.checkout.Session.create(
            mode="payment", customer_email=email, client_reference_id=str(bid),
            payment_intent_data={"capture_method": "manual"},
            allowed_payment_method_types=["card"],
            line_items=[{"quantity": 1, "price_data": {
                "currency": currency.lower(), "unit_amount": int(amount * 100),
                "product_data": {"name": "Billets d'avion"}}}],
            success_url=f"{request.host_url[:-1]}/booking/{bid}",
            cancel_url=f"{request.host_url[:-1]}/book/{offer_id}")
    except stripe.StripeError:
        app.logger.exception("Erreur Stripe")
        flash("Le paiement est indisponible. Aucun montant n'a été débité.")
        return redirect(url_for("book", offer_id=offer_id))
    with db() as c:
        c.execute("UPDATE bookings SET stripe_session_id=%s WHERE id=%s", (pay.id, bid))
    session["bookings"] = (session.get("bookings", []) + [str(bid)])[-10:]
    return redirect(pay.url, code=303)


@app.get("/booking/<uuid:bid>")
def booking(bid):
    if str(bid) not in session.get("bookings", []):
        abort(404)
    q = "SELECT * FROM bookings WHERE id=%s"
    with db() as c:
        b = c.execute(q, (bid,)).fetchone()
    if b and b["status"] == "PENDING_PAYMENT" and b["stripe_session_id"]:
        finalize(b["stripe_session_id"])
        with db() as c:
            b = c.execute(q, (bid,)).fetchone()
    return render_template("booking.html", b=b) if b else abort(404)


@app.post("/webhooks/stripe")
@csrf.exempt
def stripe_webhook():
    try:
        event = stripe.Webhook.construct_event(
            request.data, request.headers.get("Stripe-Signature", ""),
            os.environ["STRIPE_WEBHOOK_SECRET"])
    except (ValueError, stripe.SignatureVerificationError):
        abort(400)
    if event["type"] == "checkout.session.completed":
        finalize(event["data"]["object"]["id"])
    return "", 200
