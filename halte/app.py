import os, secrets
from datetime import date, timedelta
from functools import wraps
from flask import Flask, abort, flash, g, redirect, render_template, request, session, url_for
from sqlalchemy import func, select, update
from werkzeug.security import check_password_hash, generate_password_hash
from models import *

app = Flask(__name__)
app.config.update(
    SECRET_KEY=os.getenv("SECRET_KEY") or secrets.token_hex(32),
    SQLALCHEMY_DATABASE_URI=os.getenv("DATABASE_URL", "sqlite:///halte.db"),
    SESSION_COOKIE_SAMESITE="Lax")
db.init_app(app)

@app.before_request
def prepare():
    g.user = db.session.get(User, session["uid"]) if "uid" in session else None
    if g.user and session.get("pw") != g.user.password_hash[-12:]:
        session.clear()
        g.user = None
    if request.path == "/stripe/webhook":
        return
    session.setdefault("csrf", secrets.token_hex(16))
    if request.method == "POST" and request.form.get("csrf") != session["csrf"]:
        flash("Le formulaire a expiré, réessayez.")
        return redirect(url_for("index"))

def login_required(view):
    @wraps(view)
    def wrapped(*a, **k):
        if not g.user:
            flash("Connectez-vous pour continuer.")
            nxt = request.full_path if request.method == "GET" else url_for(
                "index", check_in=request.form.get("check_in"),
                check_out=request.form.get("check_out"), rooms=request.form.get("rooms"))
            return redirect(url_for("login", next=nxt))
        return view(*a, **k)
    return wrapped

def stay(src):
    """Dates et nombre de chambres, avec valeurs par défaut et bornes."""
    today = date.today()
    try:
        a = date.fromisoformat(src.get("check_in", ""))
        b = date.fromisoformat(src.get("check_out", ""))
        n = int(src.get("rooms", 1))
    except ValueError:
        a, b, n = today + timedelta(1), today + timedelta(3), 1
    if a < today or not 0 < (b - a).days <= 365:
        a, b = today + timedelta(1), today + timedelta(3)
    return a, b, min(max(n, 1), 5)

def offer(rt, a, b, n):
    """Prix total si toutes les nuits sont disponibles, sinon None."""
    count, total = db.session.execute(
        select(func.count(), func.sum(Inventory.price)).where(
            Inventory.room_type_id == rt.id, Inventory.night >= a,
            Inventory.night < b, Inventory.total - Inventory.booked >= n)).one()
    return total * n if count == (b - a).days else None

@app.get("/")
def index():
    a, b, n = stay(request.args)
    city = request.args.get("city", "").strip()
    q = select(Hotel).order_by(Hotel.name)
    if city:
        q = q.where(func.lower(Hotel.city) == city.lower())
    results = []
    for h in db.session.scalars(q):
        prices = [p for rt in h.room_types if (p := offer(rt, a, b, n)) is not None]
        if prices:
            results.append((h, min(prices)))
    return render_template("index.html", results=results, city=city, a=a, b=b, n=n)

@app.get("/hotel/<int:hid>")
def hotel(hid):
    h = db.get_or_404(Hotel, hid)
    a, b, n = stay(request.args)
    rooms = [(rt, offer(rt, a, b, n)) for rt in h.room_types]
    reviews = db.session.scalars(select(Review).join(Booking, Review.booking_id == Booking.id)
        .join(RoomType).where(RoomType.hotel_id == hid)
        .order_by(Review.created_at.desc()).limit(10)).all()
    return render_template("hotel.html", h=h, rooms=rooms, reviews=reviews, a=a, b=b, n=n)

@app.post("/book/<int:rid>")
@login_required
def book(rid):
    rt = db.get_or_404(RoomType, rid)
    a, b, n = stay(request.form)
    total = offer(rt, a, b, n)
    done = total is not None
    for i in range((b - a).days if done else 0):
        # mise à jour conditionnelle : empêche la surréservation
        res = db.session.execute(update(Inventory).where(
            Inventory.room_type_id == rid, Inventory.night == a + timedelta(i),
            Inventory.booked + n <= Inventory.total
        ).values(booked=Inventory.booked + n))
        if res.rowcount != 1:
            done = False
            break
    if not done:
        db.session.rollback()
        flash("Cette chambre n'est plus disponible à ces dates. Choisissez-en une autre.")
        return redirect(url_for("hotel", hid=rt.hotel_id))
    bk = Booking(reference=secrets.token_hex(5).upper(), user_id=g.user.id,
        room_type_id=rid, check_in=a, check_out=b, rooms=n, total_price=total)
    db.session.add(bk)
    db.session.flush()
    db.session.add(Payment(booking_id=bk.id, status="pending"))
    db.session.commit()
    return redirect(url_for("pay", bid=bk.id))

def own_booking(bid):
    bk = db.get_or_404(Booking, bid)
    if bk.user_id != g.user.id:
        abort(404)
    return bk

@app.get("/bookings")
@login_required
def bookings():
    items = db.session.scalars(select(Booking).where(Booking.user_id == g.user.id)
                               .order_by(Booking.check_in.desc())).all()
    return render_template("bookings.html", items=items, today=date.today())

@app.post("/cancel/<int:bid>")
@login_required
def cancel(bid):
    bk = own_booking(bid)
    res = db.session.execute(update(Booking).where(
        Booking.id == bid, Booking.status == "confirmed", Booking.check_in > date.today()
    ).values(status="cancelled"))
    if res.rowcount == 1:
        db.session.execute(update(Inventory).where(
            Inventory.room_type_id == bk.room_type_id,
            Inventory.night >= bk.check_in, Inventory.night < bk.check_out
        ).values(booked=Inventory.booked - bk.rooms))
        db.session.commit()
        flash("Réservation annulée.")
        pro.on_cancel(bk)
    return redirect(url_for("bookings"))

@app.post("/review/<int:bid>")
@login_required
def review(bid):
    bk = own_booking(bid)
    score = request.form.get("score", type=int)
    if (bk.status == "confirmed" and bk.check_out <= date.today()
            and not bk.review and score and 1 <= score <= 10):
        db.session.add(Review(booking_id=bid, score=score,
                              comment=request.form.get("comment", "")[:1000]))
        db.session.commit()
    return redirect(url_for("bookings"))

@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        pwd = request.form.get("password", "")
        user = db.session.scalar(select(User).where(User.email == email))
        if request.form.get("action") == "register":
            name = request.form.get("full_name", "").strip()
            if user or "@" not in email or len(pwd) < 8 or not name:
                flash("Inscription impossible : nom, e-mail non utilisé et 8 caractères minimum.")
                return render_template("login.html")
            user = User(email=email[:120], full_name=name[:100],
                        password_hash=generate_password_hash(pwd))
            db.session.add(user)
            db.session.commit()
        elif not user or not check_password_hash(user.password_hash, pwd):
            flash("E-mail ou mot de passe incorrect.")
            return render_template("login.html")
        session.clear()
        session["uid"], session["pw"] = user.id, user.password_hash[-12:]
        nxt = request.args.get("next", "")
        safe = nxt.startswith("/") and not nxt.startswith("//") and "\\" not in nxt
        return redirect(nxt if safe else url_for("index"))
    return render_template("login.html")

@app.post("/logout")
def logout():
    session.clear()
    return redirect(url_for("index"))

import pro
pro.register(app, login_required, own_booking)

import prod
prod.register(app)

@app.cli.command("init-db")
def init_db():
    db.create_all()
    print("Tables prêtes.")
