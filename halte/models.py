from datetime import datetime
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import CheckConstraint, Identity

db = SQLAlchemy()
S, I, F = db.String, db.Integer, db.ForeignKey

def pk():
    return db.Column(I, Identity(), primary_key=True)

def req(*a, **k):
    return db.Column(*a, nullable=False, **k)

class User(db.Model):
    __tablename__ = "users"
    id = pk()
    email = req(S(120), unique=True)
    password_hash = req(S(255))
    full_name = req(S(100))
    role = req(S(10), default="guest")

hotel_amenities = db.Table(
    "hotel_amenities",
    db.Column("hotel_id", F("hotels.id"), primary_key=True),
    db.Column("amenity_id", F("amenities.id"), primary_key=True))

class Amenity(db.Model):
    __tablename__ = "amenities"
    id = pk()
    name = req(S(50), unique=True)

class Hotel(db.Model):
    __tablename__ = "hotels"
    id = pk()
    owner_id = db.Column(F("users.id"))
    name = req(S(120))
    city = req(S(80), index=True)
    address = req(S(200))
    stars = req(I)
    description = db.Column(S(1000))
    amenities = db.relationship(Amenity, secondary=hotel_amenities)
    room_types = db.relationship("RoomType", backref="hotel")

class RoomType(db.Model):
    __tablename__ = "room_types"
    id = pk()
    hotel_id = req(F("hotels.id"), index=True)
    name = req(S(80))
    capacity = req(I)
    base_price = req(db.Numeric(10, 2))

class Inventory(db.Model):
    __tablename__ = "inventory"
    room_type_id = db.Column(F("room_types.id"), primary_key=True)
    night = db.Column(db.Date, primary_key=True)
    total = req(I)
    booked = req(I, default=0)
    price = req(db.Numeric(10, 2))
    __table_args__ = (CheckConstraint("booked >= 0 AND booked <= total"),)

class Booking(db.Model):
    __tablename__ = "bookings"
    id = pk()
    reference = req(S(12), unique=True)
    user_id = req(F("users.id"), index=True)
    room_type_id = req(F("room_types.id"), index=True)
    check_in = req(db.Date)
    check_out = req(db.Date)
    rooms = req(I)
    total_price = req(db.Numeric(10, 2))
    status = req(S(10), default="confirmed")
    created_at = req(db.DateTime, default=datetime.utcnow)
    room_type = db.relationship(RoomType)
    review = db.relationship("Review", uselist=False)

class Review(db.Model):
    __tablename__ = "reviews"
    id = pk()
    booking_id = req(F("bookings.id"), unique=True)
    score = req(I)
    comment = db.Column(S(1000))
    created_at = req(db.DateTime, default=datetime.utcnow)

class Photo(db.Model):
    __tablename__ = "photos"
    id = pk()
    hotel_id = req(F("hotels.id"), index=True)
    room_type_id = db.Column(F("room_types.id"))
    filename = req(S(60))

class Payment(db.Model):
    __tablename__ = "payments"
    booking_id = db.Column(F("bookings.id"), primary_key=True)
    provider_ref = db.Column(S(255))
    status = req(S(10), default="pending")

Hotel.photos = db.relationship(Photo, order_by=Photo.id.desc())
