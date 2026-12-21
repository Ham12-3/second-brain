-- Runs once, when the data volume is first created.
-- The app database gets its extensions from Alembic; this only prepares the test database.
CREATE DATABASE brainos_test OWNER brainos;
CREATE DATABASE brainos_eval OWNER brainos;
