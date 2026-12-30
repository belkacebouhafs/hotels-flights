import logging
import os
import smtplib
import ssl
from email.message import EmailMessage


def send_confirmation(booking, offer, order):
    try:
        msg = EmailMessage()
        msg["Subject"] = f"Réservation confirmée : {order['booking_reference']}"
        msg["From"] = os.environ["MAIL_FROM"]
        msg["To"] = booking["email"]
        vols = "\n".join(
            f"{seg['origin']['iata_code']} -> {seg['destination']['iata_code']} : "
            f"{seg['departing_at'][:16].replace('T', ' ')}"
            for s in offer["slices"] for seg in s["segments"])
        msg.set_content(
            f"Bonjour,\n\nVotre réservation est confirmée.\n"
            f"Référence : {order['booking_reference']}\n\n{vols}\n\n"
            f"Montant : {booking['amount']} {booking['currency']}\n")
        with smtplib.SMTP(os.environ["SMTP_HOST"], int(os.environ["SMTP_PORT"]), timeout=10) as s:
            if os.environ.get("SMTP_STARTTLS") == "1":
                s.starttls(context=ssl.create_default_context())
            if os.environ.get("SMTP_USER"):
                s.login(os.environ["SMTP_USER"], os.environ["SMTP_PASSWORD"])
            s.send_message(msg)
    except Exception:
        logging.exception("E-mail de confirmation non envoyé")
