#!/bin/sh
# One PostgreSQL service, two databases (HD-06): platform (with app data) and Keycloak.
set -e
psql -v ON_ERROR_STOP=1 -U postgres <<SQL
-- marsa_owner owns the tables and runs migrations only; the platform signs in as marsa, which can add to the
-- audit log but never change it or switch off its guard (NFR-07).
create role marsa_owner login password '${POSTGRES_MARSA_OWNER_PASSWORD}';
create database marsa owner marsa_owner;
create role marsa login password '${POSTGRES_MARSA_PASSWORD}';
create role keycloak login password '${POSTGRES_KEYCLOAK_PASSWORD}';
create database keycloak owner keycloak;
SQL
