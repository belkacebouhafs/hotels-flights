"""Production : configuration, mot de passe oublié, webhook, maintenance, démo."""
import os, secrets, smtplib, threading
from datetime import date, datetime, timedelta
from email.message import EmailMessage
from flask import abort, flash, redirect, render_template, request, url_for
from itsdangerous import BadData, URLSafeTimedSerializer
from sqlalchemy import delete, func, select, update
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.security import generate_password_hash
from models import *
import pro, demo

DEV = os.getenv("APP_ENV") == "development"

def release(bk):
    res = db.session.execute(update(Booking).where(Booking.id == bk.id, Booking.status == "confirmed")
                             .values(status="cancelled"))
    if res.rowcount == 1:
        db.session.execute(update(Inventory).where(Inventory.room_type_id == bk.room_type_id,
            Inventory.night >= bk.check_in, Inventory.night < bk.check_out)
            .values(booked=Inventory.booked - bk.rooms))

def send(to, body):
    msg = EmailMessage()
    msg["Subject"], msg["From"], msg["To"] = "Halte : nouveau mot de passe", os.environ["MAIL_FROM"], to
    msg.set_content(body)
    with smtplib.SMTP(os.environ["SMTP_HOST"], int(os.getenv("SMTP_PORT", 587)), timeout=20) as s:
        s.starttls()
        if os.getenv("SMTP_USER"):
            s.login(os.environ["SMTP_USER"], os.environ["SMTP_PASSWORD"])
        s.send_message(msg)

def register(app):
    if not DEV:
        need = ("SECRET_KEY", "DATABASE_URL", "BASE_URL", "STRIPE_SECRET_KEY",
                "STRIPE_WEBHOOK_SECRET", "SMTP_HOST", "MAIL_FROM")
        missing = [k for k in need if not os.getenv(k)]
        if missing:
            raise RuntimeError("Variables manquantes : " + ", ".join(missing))
        app.config["SESSION_COOKIE_SECURE"] = True
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1)
    app.config["BASE_URL"] = os.getenv("BASE_URL", "http://127.0.0.1:5000").rstrip("/")
    signer = URLSafeTimedSerializer(app.config["SECRET_KEY"], salt="reset")

    @app.route("/forgot", methods=["GET", "POST"])
    def forgot():
        if request.method == "POST":
            u = db.session.scalar(select(User).where(User.email == request.form.get("email", "").strip().lower()))
            if u:
                token = signer.dumps([u.id, u.password_hash[-12:]])
                link = app.config["BASE_URL"] + url_for("reset", token=token)
                threading.Thread(target=send, args=(u.email, f"Lien valable 30 minutes :\n{link}")).start()
            flash("Si ce compte existe, un e-mail vient d'être envoyé.")
        return render_template("reset.html", token=None)

    @app.route("/reset/<token>", methods=["GET", "POST"])
    def reset(token):
        try:
            uid, tail = signer.loads(token, max_age=1800)
        except BadData:
            abort(404)
        u = db.session.get(User, uid)
        if not u or u.password_hash[-12:] != tail:  # lien à usage unique
            abort(404)
        if request.method == "POST":
            pwd = request.form.get("password", "")
            if len(pwd) >= 8:
                u.password_hash = generate_password_hash(pwd)
                db.session.commit()
                flash("Mot de passe modifié.")
                return redirect(url_for("login"))
            flash("8 caractères minimum.")
        return render_template("reset.html", token=token)

    @app.post("/stripe/webhook")
    def webhook():
        try:
            event = pro.stripe.Webhook.construct_event(request.get_data(),
                request.headers.get("Stripe-Signature", ""), os.environ["STRIPE_WEBHOOK_SECRET"])
        except Exception:
            abort(400)
        if event["type"] in ("checkout.session.completed", "checkout.session.async_payment_succeeded"):
            s = event["data"]["object"]
            if s["payment_status"] == "paid":
                bid = int(s["metadata"]["booking_id"])
                bk, p = db.session.get(Booking, bid), db.session.get(Payment, bid)
                if bk and p and p.status == "pending":
                    p.status, p.provider_ref = "paid", s["payment_intent"]
                    if bk.status == "cancelled":  # payé trop tard : remboursement
                        pro.stripe.Refund.create(payment_intent=p.provider_ref)
                        p.status = "refunded"
                    db.session.commit()
        return "", 200

    @app.cli.command("maintenance")
    def maintenance():
        limit = datetime.utcnow() - timedelta(minutes=40)
        rows = db.session.execute(select(Booking, Payment).join(Payment, Payment.booking_id == Booking.id)
            .where(Booking.status == "confirmed", Payment.status == "pending", Booking.created_at < limit)).all()
        for bk, p in rows:
            try:
                if pro.KEY and p.provider_ref:
                    pro.sync(bk)
                    if p.status == "paid":
                        continue
                    if pro.stripe.checkout.Session.retrieve(p.provider_ref).status == "open":
                        pro.stripe.checkout.Session.expire(p.provider_ref)
                release(bk)
                db.session.commit()
            except Exception:
                db.session.rollback()
                app.logger.exception("Expiration impossible : %s", bk.reference)
        for rt in db.session.scalars(select(RoomType)).all():
            last = db.session.scalar(select(Inventory).where(Inventory.room_type_id == rt.id)
                                     .order_by(Inventory.night.desc()).limit(1))
            if last:
                night = max(last.night + timedelta(1), date.today())
                while night < date.today() + timedelta(365):
                    db.session.add(Inventory(room_type_id=rt.id, night=night, total=last.total, price=rt.base_price))
                    night += timedelta(1)
        db.session.commit()

    demo.register(app)
