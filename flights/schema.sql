CREATE TABLE bookings (
  id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  status            text NOT NULL DEFAULT 'PENDING_PAYMENT' CHECK (status IN
                    ('PENDING_PAYMENT','ORDERING','CONFIRMED','FAILED','TO_VERIFY')),
  offer_id          text NOT NULL,
  offer             jsonb NOT NULL,              -- copie figée : vols, prix, conditions
  amount            numeric(12,2) NOT NULL CHECK (amount > 0),
  currency          char(3) NOT NULL,
  email             text NOT NULL,
  phone             text NOT NULL,
  stripe_session_id text UNIQUE,
  stripe_intent_id  text UNIQUE,
  duffel_order_id   text UNIQUE,
  pnr               text,
  error             text,
  created_at        timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ON bookings (status, created_at);

CREATE TABLE passengers (
  id                  bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  booking_id          uuid NOT NULL REFERENCES bookings ON DELETE CASCADE,
  duffel_passenger_id text NOT NULL,
  title               text NOT NULL,
  gender              char(1) NOT NULL CHECK (gender IN ('m','f')),
  given_name          text NOT NULL,
  family_name         text NOT NULL,
  born_on             date NOT NULL,
  UNIQUE (booking_id, duffel_passenger_id)
);

CREATE TABLE booking_events (
  id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  booking_id uuid NOT NULL REFERENCES bookings ON DELETE CASCADE,
  status     text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE FUNCTION log_booking_status() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  INSERT INTO booking_events (booking_id, status) VALUES (NEW.id, NEW.status);
  RETURN NEW;
END $$;

CREATE TRIGGER booking_status_log AFTER INSERT OR UPDATE OF status ON bookings
  FOR EACH ROW EXECUTE FUNCTION log_booking_status();
