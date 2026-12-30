import os
import httpx
import psycopg
import stripe
from mailer import send_confirmation
from dotenv import load_dotenv
from psycopg.rows import dict_row

load_dotenv()
stripe.api_key = os.environ["STRIPE_SECRET_KEY"]
if not stripe.api_key.startswith("sk_test_"):
    raise RuntimeError("Clé Stripe de test exigée")
TOKEN = os.environ["DUFFEL_ACCESS_TOKEN"]
if not TOKEN.startswith("duffel_test_"):
    raise RuntimeError("Jeton Duffel de test exigé")

duffel = httpx.Client(base_url="https://api.duffel.com", timeout=httpx.Timeout(60, connect=5),
                      transport=httpx.HTTPTransport(local_address="0.0.0.0", retries=2),
                      headers={"Authorization": f"Bearer {TOKEN}", "Duffel-Version": "v2"})


def api(method, url, **kw):
    r = duffel.request(method, url, **kw)
    r.raise_for_status()
    return r.json()["data"]


def db():
    """Une transaction : commit à la sortie du bloc with, rollback si erreur."""
    return psycopg.connect(os.environ["DATABASE_URL"], row_factory=dict_row)


def set_status(bid, status, error=None, order=None):
    order = order or {}
    with db() as c:
        c.execute("UPDATE bookings SET status=%s, error=%s, duffel_order_id=%s, pnr=%s WHERE id=%s",
                  (status, error, order.get("id"), order.get("booking_reference"), bid))


def fail(bid, intent_id, reason):
    stripe.PaymentIntent.cancel(intent_id)   # libère l'autorisation, aucun débit
    set_status(bid, "FAILED", reason)


def finalize(session_id):
    """Appelée par la page de retour ET le webhook : ne commande qu'une fois."""
    session = stripe.checkout.Session.retrieve(session_id)
    if session.status != "complete":
        return
    intent = stripe.PaymentIntent.retrieve(session.payment_intent)
    if intent.status != "requires_capture":
        return
    with db() as c:
        b = c.execute("""UPDATE bookings SET status='ORDERING', stripe_intent_id=%s
                         WHERE stripe_session_id=%s AND status='PENDING_PAYMENT'
                         RETURNING *""", (intent.id, session_id)).fetchone()
        if not b:
            return
        people = c.execute("SELECT * FROM passengers WHERE booking_id=%s ORDER BY id",
                           (b["id"],)).fetchall()
    try:
        offer = api("GET", f"/air/offers/{b['offer_id']}")
    except httpx.HTTPError:
        return fail(b["id"], intent.id, "Offre expirée ou indisponible")
    if (offer["total_amount"], offer["total_currency"]) != (str(b["amount"]), b["currency"]):
        return fail(b["id"], intent.id, "Le prix a changé")

    payload = {"data": {
        "type": "instant", "selected_offers": [b["offer_id"]],
        "metadata": {"booking_id": str(b["id"])},
        "passengers": [{
            "id": p["duffel_passenger_id"], "title": p["title"], "gender": p["gender"],
            "given_name": p["given_name"], "family_name": p["family_name"],
            "born_on": p["born_on"].isoformat(), "email": b["email"],
            "phone_number": b["phone"]} for p in people],
        "payments": [{"type": "balance", "amount": offer["total_amount"],
                      "currency": offer["total_currency"]}]}}
    try:
        order = api("POST", "/air/orders", json=payload)
    except httpx.HTTPStatusError as e:
        if e.response.status_code in (400, 422):      # refus certain
            print("Erreur Duffel :", e.response.text, flush=True)
            return fail(b["id"], intent.id, "Réservation refusée par la compagnie")
        return set_status(b["id"], "TO_VERIFY", f"Duffel HTTP {e.response.status_code}")
    except httpx.HTTPError:                           # résultat inconnu : ne pas relancer
        return set_status(b["id"], "TO_VERIFY", "Pas de réponse de Duffel")
    set_status(b["id"], "CONFIRMED", order=order)
    try:
        stripe.PaymentIntent.capture(intent.id)
    except stripe.StripeError:
        set_status(b["id"], "TO_VERIFY", "Billet émis, capture à vérifier", order)
    else:
        send_confirmation(b, offer, order)
