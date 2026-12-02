-- Executed once by Postgres entrypoint when the data volume is initialized.
CREATE DATABASE horilla_db;
CREATE DATABASE hr_assistant;

\connect hr_assistant
CREATE EXTENSION IF NOT EXISTS vector;
