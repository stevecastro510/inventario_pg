#!/bin/bash
# Crea los roles de la base. La clave de la aplicación viene del archivo .env
# (variable APP_DB_PASSWORD que pasa docker-compose). Este archivo debe tener
# finales de línea tipo Linux (LF).
set -e

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
     -v app_pw="$APP_DB_PASSWORD" <<'EOSQL'
-- Cuenta que usa la aplicación de inventario.
CREATE ROLE inventario_app LOGIN PASSWORD :'app_pw';

-- Roles "de grupo" (sin login) para otros programas:
--   rol_lectura     -> puede consultar las vistas del inventario
--   rol_movimientos -> lo anterior + registrar movimientos de stock
CREATE ROLE rol_lectura NOLOGIN;
CREATE ROLE rol_movimientos NOLOGIN;
EOSQL
