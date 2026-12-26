#!/usr/bin/env python3
"""Instala (o actualiza) el esquema de servicio técnico en la base del inventario.

    docker compose --profile instalar run --rm servicio_instalar

Se puede ejecutar varias veces sin problema. Crea el esquema, las tablas, la cuenta de base
de datos "servicio_app" (con la clave DB_SERVICIO_PASSWORD del archivo .env) y sus permisos.
"""
import os
import sys

import psycopg
from psycopg import sql

RUTA = os.path.dirname(os.path.abspath(__file__))


def main():
    admin_pw = os.environ.get("DB_ADMIN_PASSWORD", "")
    servicio_pw = os.environ.get("DB_SERVICIO_PASSWORD", "")
    if not admin_pw or not servicio_pw:
        sys.exit("Faltan DB_ADMIN_PASSWORD o DB_SERVICIO_PASSWORD en el archivo .env.")

    con = psycopg.connect(host=os.environ.get("PGHOST", "db"), dbname=os.environ.get("PGDATABASE", "inventario"),
                          user="inventario_admin", password=admin_pw, autocommit=True)
    existe = con.execute("SELECT to_regclass('comun.usuarios')").fetchone()[0]
    if not existe:
        sys.exit("No existe comun.usuarios: primero debe estar instalado el inventario (docker compose up -d).")

    with open(os.path.join(RUTA, "db", "001_servicio_tecnico.sql"), encoding="utf-8") as f:
        con.execute(f.read())
    print("Esquema servicio_tecnico listo.")

    hay_rol = con.execute("SELECT 1 FROM pg_roles WHERE rolname = 'servicio_app'").fetchone()
    verbo = "ALTER" if hay_rol else "CREATE"
    con.execute(sql.SQL(verbo + " ROLE servicio_app LOGIN PASSWORD {}").format(sql.Literal(servicio_pw)))
    print(f"Cuenta servicio_app {'actualizada' if hay_rol else 'creada'}.")

    with open(os.path.join(RUTA, "db", "002_permisos.sql"), encoding="utf-8") as f:
        con.execute(f.read())
    print("Permisos aplicados.")
    print("\nSiguiente paso: crear al jefe de servicio, por ejemplo")
    print("  docker compose run --rm servicio python app.py agregar-personal USUARIO jefe T-01")
    con.close()


if __name__ == "__main__":
    main()
