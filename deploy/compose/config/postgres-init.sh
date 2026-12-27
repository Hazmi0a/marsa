#!/bin/sh
# One PostgreSQL service, two databases (HD-06): platform (with app data) and Keycloak.
set -e
psql -v ON_ERROR_STOP=1 -U postgres <<SQL
create role marsa login password '${POSTGRES_MARSA_PASSWORD}';
create database marsa owner marsa;
create role keycloak login password '${POSTGRES_KEYCLOAK_PASSWORD}';
create database keycloak owner keycloak;
SQL
