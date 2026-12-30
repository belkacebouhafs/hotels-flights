import sys
from pathlib import Path

import stripe

from services import db, finalize


def init_db():
    with db() as c:
        if c.execute("SELECT to_regclass('bookings') AS t").fetchone()["t"]:
            print("Base déjà initialisée.")
            return
        c.execute(Path(__file__).with_name("schema.sql").read_text())
    print("Schéma créé.")


def seed_demo():
    with db() as c:
        c.execute("""INSERT INTO bookings (status, offer_id, offer, amount, currency, email, phone, pnr)
                     SELECT 'CONFIRMED','off_demo','{"slices":[]}',199,'EUR',
                            'demo@example.com','+33600000000','DEMO01'
                     WHERE NOT EXISTS (SELECT 1 FROM bookings WHERE offer_id='off_demo')""")
    print("Réservation de démonstration présente.")


def maintenance():
    with db() as c:
        pending = c.execute("""SELECT id, stripe_session_id,
                                      created_at < now() - interval '1 hour' AS old
                               FROM bookings WHERE status='PENDING_PAYMENT'
                               AND created_at < now() - interval '5 minutes'""").fetchall()
        c.execute("""UPDATE bookings b SET status='TO_VERIFY', error='Commande interrompue'
                     WHERE status='ORDERING' AND NOT EXISTS (
                       SELECT 1 FROM booking_events e WHERE e.booking_id=b.id
                       AND e.status='ORDERING' AND e.created_at > now() - interval '10 minutes')""")
    for b in pending:
        sid = b["stripe_session_id"]
        state = stripe.checkout.Session.retrieve(sid).status if sid else None
        if state == "complete":
            finalize(sid)
        elif state == "expired" or (not sid and b["old"]):
            with db() as c:
                c.execute("""UPDATE bookings SET status='FAILED', error='Paiement abandonné'
                             WHERE id=%s AND status='PENDING_PAYMENT'""", (b["id"],))


if __name__ == "__main__":
    commands = {"init-db": init_db, "seed-demo": seed_demo, "maintenance": maintenance}
    if len(sys.argv) != 2 or sys.argv[1] not in commands:
        sys.exit("Usage : cli.sh init-db | seed-demo | maintenance")
    commands[sys.argv[1]]()
