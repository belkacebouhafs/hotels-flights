"""Jeu de démonstration avec illustrations SVG générées (aucune photo tierce)."""
import os, secrets
from datetime import date, timedelta
from sqlalchemy import delete, select
from werkzeug.security import generate_password_hash
from models import *

OLD = ("Hôtel des Canaux", "Le Belvédère", "Les Pins Bleus")
# nom, ville, étoiles, prix, couleur du ciel, couleur de façade, équipements, texte
DATA = [
 ("Hôtel des Canaux", "Paris", 3, 95, "#9cc7e0", "#c8745a", ("Wifi",), "Une adresse calme au bord de l'eau, à deux pas des cafés."),
 ("Le Belvédère", "Lyon", 4, 120, "#f3b98a", "#e8d3a8", ("Wifi", "Parking"), "Vue sur les toits et petit déjeuner en terrasse."),
 ("Les Pins Bleus", "Nice", 4, 140, "#7fc8e8", "#f4ede0", ("Wifi", "Piscine", "Parking"), "Piscine, pins et lumière du Sud."),
 ("La Maison Ambre", "Bordeaux", 5, 190, "#e7a1a1", "#e9c46a", ("Wifi", "Spa"), "Chambres spacieuses dans une demeure élégante.")]

def rect(x, y, w, h, c):
    return f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="6" fill="{c}"/>'

def art(kind, sky, wall):
    if kind == "facade":
        body = rect(0, 0, 800, 500, sky) + rect(0, 410, 800, 90, "#557a55") + rect(170, 110, 460, 310, wall)
        body += "".join(rect(x, y, 55, 65, "#24505c") for x in (205, 300, 445, 540) for y in (145, 250))
        body += rect(365, 320, 70, 100, "#5a3b2e")
    elif kind == "piscine":
        body = rect(0, 0, 800, 500, sky) + rect(0, 250, 800, 250, "#e8dcc4") + rect(120, 300, 560, 150, "#2a9fb8")
        body += rect(60, 130, 18, 160, "#6b4a32") + '<circle cx="70" cy="130" r="65" fill="#3f7d4e"/>'
    else:
        body = rect(0, 0, 800, 500, wall) + rect(0, 380, 800, 120, "#8a6248") + rect(470, 60, 240, 200, sky)
        body += rect(90, 200, 320, 110, "#31524d") + rect(70, 290, 400, 120, "#fbf7ef") + rect(70, 345, 400, 65, "#c85f4b")
        body += rect(120, 260, 110, 45, "#fff") + rect(260, 260, 110, 45, "#fff")
    return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 800 500">{body}</svg>'

def register(app):
    folder = os.path.join(app.static_folder, "uploads")

    @app.cli.command("seed-demo")
    def seed():
        os.makedirs(folder, exist_ok=True)
        amen = {}
        for name, city, stars, price, sky, wall, am, text in DATA:
            h = db.session.scalar(select(Hotel).where(Hotel.name == name))
            if not h:
                for a in am:
                    if a not in amen:
                        amen[a] = db.session.scalar(select(Amenity).where(Amenity.name == a)) or Amenity(name=a)
                h = Hotel(name=name, city=city, stars=stars, address=f"Centre de {city} (fictif)",
                          description=text, amenities=[amen[a] for a in am])
                h.room_types = [RoomType(name="Double", capacity=2, base_price=price),
                                RoomType(name="Familiale", capacity=4, base_price=price + 60)]
                db.session.add(h)
                db.session.flush()
                for rt in h.room_types:
                    db.session.add_all(Inventory(room_type_id=rt.id, night=date.today() + timedelta(i),
                                                 total=5, price=rt.base_price) for i in range(365))
            if h.photos:
                continue
            shots = [("chambre", None), ("piscine" if "Piscine" in am else "chambre", None), ("facade", None)]
            shots += [("chambre", rt.id) for rt in h.room_types]
            for kind, rid in shots:  # la dernière photo d'hôtel ajoutée (façade) sert de couverture
                fn = f"demo-{secrets.token_hex(8)}.svg"
                with open(os.path.join(folder, fn), "w") as f:
                    f.write(art(kind, sky, wall))
                db.session.add(Photo(hotel_id=h.id, room_type_id=rid, filename=fn))
        db.session.commit()
        print("Démo installée.")

    @app.cli.command("purge-demo")
    def purge():
        names = [d[0] for d in DATA]
        hids = select(Hotel.id).where(Hotel.name.in_(names))
        rids = select(RoomType.id).where(RoomType.hotel_id.in_(hids))
        bids = select(Booking.id).where(Booking.room_type_id.in_(rids))
        for q in (delete(Review).where(Review.booking_id.in_(bids)),
                  delete(Payment).where(Payment.booking_id.in_(bids)),
                  delete(Booking).where(Booking.room_type_id.in_(rids)),
                  delete(Inventory).where(Inventory.room_type_id.in_(rids)),
                  delete(Photo).where(Photo.hotel_id.in_(hids)),
                  delete(RoomType).where(RoomType.hotel_id.in_(hids)),
                  delete(hotel_amenities).where(hotel_amenities.c.hotel_id.in_(hids)),
                  delete(Hotel).where(Hotel.name.in_(names))):
            db.session.execute(q)
        u = db.session.scalar(select(User).where(User.email == "demo@example.com"))
        if u:  # compte désactivé
            u.password_hash, u.role = generate_password_hash(secrets.token_hex(32)), "guest"
        db.session.commit()
        print("Données de démo supprimées.")
