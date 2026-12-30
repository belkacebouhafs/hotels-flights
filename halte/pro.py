"""Paiement (Stripe Checkout) et espace hôtelier."""
import os, secrets, time
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
import click
from flask import abort, flash, g, redirect, render_template, request, url_for
from sqlalchemy import select, update
from models import *

KEY = os.getenv("STRIPE_SECRET_KEY")
if KEY:
    import stripe
    stripe.api_key = KEY

def payment_for(bid):
    p = db.session.get(Payment, bid)
    if not p:
        p = Payment(booking_id=bid, status="pending")
        db.session.add(p)
    return p

def sync(bk):
    """Vérifie auprès de Stripe : on ne se fie jamais à l'URL de retour."""
    p = db.session.get(Payment, bk.id)
    if KEY and p and p.status == "pending" and p.provider_ref:
        s = stripe.checkout.Session.retrieve(p.provider_ref)
        if s.payment_status == "paid":
            p.status, p.provider_ref = "paid", s.payment_intent
            db.session.commit()

def on_cancel(bk):
    p = db.session.get(Payment, bk.id)
    if not (KEY and p and p.provider_ref):
        return
    try:
        sync(bk)
        if p.status == "paid":
            stripe.Refund.create(payment_intent=p.provider_ref)
            p.status = "refunded"
            db.session.commit()
            flash("Remboursement demandé.")
        else:
            stripe.checkout.Session.expire(p.provider_ref)
    except stripe.StripeError:
        flash("Contactez l'hôtel pour vérifier le remboursement.")

def register(app, login_required, own_booking):
    app.config["MAX_CONTENT_LENGTH"] = 5 * 1024 * 1024
    folder = os.path.join(app.static_folder, "uploads")

    @app.context_processor
    def helpers():
        return {"payment": lambda bid: db.session.get(Payment, bid), "stripe_on": bool(KEY)}

    @app.route("/pay/<int:bid>", methods=["GET", "POST"])
    @login_required
    def pay(bid):
        bk = own_booking(bid)
        if bk.status != "confirmed":
            abort(404)
        sync(bk)
        p = payment_for(bid)
        if p.status == "paid":
            db.session.commit()
            flash("Paiement reçu, réservation confirmée.")
            return redirect(url_for("bookings"))
        if request.method == "POST":
            if not KEY:  # démonstration : aucune carte demandée
                p.status = "paid"
                db.session.commit()
                return redirect(url_for("pay", bid=bid))
            if p.provider_ref:
                try:
                    stripe.checkout.Session.expire(p.provider_ref)
                except stripe.StripeError:
                    pass
            s = stripe.checkout.Session.create(
                mode="payment", metadata={"booking_id": str(bid)},
                expires_at=int(time.time()) + 1860, customer_email=g.user.email,
                line_items=[{"quantity": 1, "price_data": {
                    "currency": "eur", "unit_amount": int(bk.total_price * 100),
                    "product_data": {"name": f"Réservation {bk.reference}"}}}],
                success_url=app.config["BASE_URL"] + url_for("pay", bid=bid),
                cancel_url=app.config["BASE_URL"] + url_for("bookings"))
            p.provider_ref = s.id
            db.session.commit()
            return redirect(s.url, 303)
        db.session.commit()
        return render_template("pay.html", bk=bk)

    def owned(hid):
        if g.user.role != "owner":
            abort(403)
        h = db.get_or_404(Hotel, hid)
        if h.owner_id != g.user.id:
            abort(404)
        return h

    def save_photo(h, rid=None):
        f = request.files.get("photo")
        if not f or not f.filename:
            return
        head = f.stream.read(12)
        f.stream.seek(0)
        ext = ("jpg" if head.startswith(b"\xff\xd8\xff") else
               "png" if head.startswith(b"\x89PNG") else
               "webp" if head[8:12] == b"WEBP" else None)
        if not ext:
            return flash("Photo refusée : JPG, PNG ou WebP uniquement.")
        name = f"{secrets.token_hex(12)}.{ext}"
        os.makedirs(folder, exist_ok=True)
        f.save(os.path.join(folder, name))
        db.session.add(Photo(hotel_id=h.id, room_type_id=rid, filename=name))

    @app.route("/manage", methods=["GET", "POST"])
    @login_required
    def manage():
        if g.user.role != "owner":
            abort(403)
        if request.method == "POST":
            v = {k: request.form.get(k, "").strip() for k in ("name", "city", "address", "description")}
            stars = request.form.get("stars", type=int)
            if v["name"] and v["city"] and v["address"] and stars in range(1, 6):
                h = Hotel(owner_id=g.user.id, stars=stars, name=v["name"][:120], city=v["city"][:80],
                          address=v["address"][:200], description=v["description"][:1000])
                db.session.add(h)
                db.session.flush()
                save_photo(h)
                db.session.commit()
                return redirect(url_for("manage_hotel", hid=h.id))
            flash("Complétez tous les champs.")
        hotels = db.session.scalars(select(Hotel).where(Hotel.owner_id == g.user.id)).all()
        return render_template("manage.html", hotels=hotels, h=None)

    @app.route("/manage/<int:hid>", methods=["GET", "POST"])
    @login_required
    def manage_hotel(hid):
        h = owned(hid)
        if request.method == "POST":
            f = request.form
            if f.get("action") == "photo":
                rid = f.get("room_type_id", type=int)
                if rid and rid not in [r.id for r in h.room_types]:
                    abort(404)
                save_photo(h, rid)
            else:
                try:
                    price = Decimal(f.get("price", ""))
                except InvalidOperation:
                    price = Decimal(0)
                name, cap, total = f.get("name", "").strip(), f.get("capacity", type=int), f.get("total", type=int)
                if name and cap and 0 < cap <= 20 and total and 0 < total <= 500 and price.is_finite() and 0 < price < 100000:
                    rt = RoomType(hotel_id=h.id, name=name[:80], capacity=cap, base_price=price)
                    db.session.add(rt)
                    db.session.flush()
                    db.session.add_all(Inventory(room_type_id=rt.id, night=date.today() + timedelta(i),
                                                 total=total, price=price) for i in range(365))
                else:
                    flash("Valeurs de chambre invalides.")
            db.session.commit()
            return redirect(url_for("manage_hotel", hid=hid))
        return render_template("manage.html", h=h)

    @app.cli.command("make-owner")
    @click.argument("email")
    def make_owner(email):
        u = db.session.scalar(select(User).where(User.email == email.lower()))
        if not u:
            return print("Compte introuvable.")
        u.role = "owner"
        db.session.execute(update(Hotel).where(Hotel.owner_id.is_(None)).values(owner_id=u.id))
        db.session.commit()
        print("Compte hôtelier activé.")
