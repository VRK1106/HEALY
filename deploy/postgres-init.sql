CREATE ROLE app LOGIN PASSWORD 'app';
CREATE TABLE orders (id bigserial PRIMARY KEY, item text NOT NULL, created timestamptz DEFAULT now());
GRANT ALL ON orders TO app;
GRANT ALL ON SEQUENCE orders_id_seq TO app;
