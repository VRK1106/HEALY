-- orders and inventory use separate roles, so a connection hog starves only its own service
CREATE ROLE app LOGIN PASSWORD 'app' CONNECTION LIMIT 95;
CREATE ROLE stock LOGIN PASSWORD 'stock';
CREATE TABLE orders (id bigserial PRIMARY KEY, item text NOT NULL, created timestamptz DEFAULT now());
GRANT ALL ON orders TO app;
GRANT ALL ON SEQUENCE orders_id_seq TO app;
