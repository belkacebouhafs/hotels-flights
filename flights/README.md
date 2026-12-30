# Embarq : réservation de vols (test)

## Installation
    sudo apt install python3-venv postgresql
    sudo -u postgres createuser -P flights
    sudo -u postgres createdb -O flights flights
    python3 -m venv .venv && source .venv/bin/activate
    pip install -r requirements.txt
    cp .env.example .env && chmod 600 .env   # puis renseigner les clés
    psql -h localhost -U flights -d flights -f schema.sql
    flask --app app run

## Stripe (mode test)
Clé `sk_test_...` : tableau de bord Stripe, Developers > API keys.
Webhook en local (Stripe CLI), puis copier le `whsec_...` affiché dans `.env` :

    stripe listen --forward-to localhost:5000/webhooks/stripe

Carte de test : 4242 4242 4242 4242, date future, CVC au choix.

## Avant la production
Comptes clients, e-mails, annulation et remboursement, back-office, passeports,
enfants, traitement des statuts TO_VERIFY et ORDERING bloqués, limitation de débit,
HTTPS avec Gunicorn et Nginx, pages légales.
