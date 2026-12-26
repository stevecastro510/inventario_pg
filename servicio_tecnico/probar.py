#!/usr/bin/env python3
"""Verificación del servicio técnico contra PostgreSQL real.

    docker compose --profile prueba run --rm servicio_verificar

Antes debe haberse ejecutado la instalación (crea la cuenta servicio_app):
    docker compose --profile instalar run --rm servicio_instalar

Crea una base temporal ("servicio_prueba") con el esquema del inventario y el de servicio técnico,
ejecuta los escenarios de la API (permisos, asignación, conflictos, flujo, PDF) y comprueba los
permisos de la cuenta de base de datos. Al terminar borra la base temporal; no toca tus datos.
"""
import os
import sys

import psycopg
from psycopg import errors as pgerr

HOST = os.environ.get("PGHOST", "db")
ADMIN_PW = os.environ["DB_ADMIN_PASSWORD"]
SERVICIO_PW = os.environ.get("DB_SERVICIO_PASSWORD", "")
BD = "servicio_prueba"
RUTA = os.path.dirname(os.path.abspath(__file__))
INVENTARIO_INIT = "/db_inventario"

fallos = []


def ok(cond, msg):
    print(("OK    " if cond else "FALLA ") + msg)
    if not cond:
        fallos.append(msg)


def admin(dbname):
    return psycopg.connect(host=HOST, dbname=dbname, user="inventario_admin", password=ADMIN_PW, autocommit=True)


def limpiar():
    try:
        with admin("inventario") as con:
            con.execute(f"DROP DATABASE IF EXISTS {BD} WITH (FORCE)")
    except Exception as e:  # noqa: BLE001
        print("Aviso al limpiar:", e)


def main():
    with admin("inventario") as con:
        if not con.execute("SELECT 1 FROM pg_roles WHERE rolname = 'servicio_app'").fetchone():
            sys.exit("Falta la cuenta servicio_app. Primero ejecuta:\n"
                     "  docker compose --profile instalar run --rm servicio_instalar")
        con.execute(f"DROP DATABASE IF EXISTS {BD} WITH (FORCE)")
        con.execute(f"CREATE DATABASE {BD}")

    adm = admin(BD)
    for ruta in (os.path.join(INVENTARIO_INIT, "02_esquema.sql"), os.path.join(INVENTARIO_INIT, "03_permisos.sql"),
                 os.path.join(RUTA, "db", "001_servicio_tecnico.sql"), os.path.join(RUTA, "db", "002_permisos.sql")):
        with open(ruta, encoding="utf-8") as f:
            adm.execute(f.read())
    ok(True, "esquemas y permisos se crean sin errores")

    os.environ.update(PGDATABASE=BD, PGUSER="servicio_app", PGPASSWORD=SERVICIO_PW)
    sys.path.insert(0, RUTA)
    sys.path.insert(0, os.path.join(RUTA, "pruebas"))
    import app as A
    import escenarios
    from werkzeug.security import generate_password_hash

    def sql_valor(q, params=None):
        cur = adm.execute(q, params)
        return cur.fetchone()[0] if cur.description else None

    def usuario(u, nombre, rol, codigo):
        i = adm.execute("INSERT INTO comun.usuarios(usuario, nombre, clave_hash, rol) VALUES (%s, %s, %s, 'editor') RETURNING id",
                        (u, nombre, generate_password_hash(escenarios.CLAVE))).fetchone()[0]
        if rol:
            adm.execute("INSERT INTO servicio_tecnico.personal(usuario_id, rol, codigo, activo) VALUES (%s, %s, %s, 1)", (i, rol, codigo))
        return i

    escenarios.correr(A, ok, sql_valor, usuario)

    # ------------------------------------------------------------ cuenta de base de datos (permisos mínimos)
    con = psycopg.connect(host=HOST, dbname=BD, user="servicio_app", password=SERVICIO_PW, autocommit=True)

    def falla(q, clase, msg):
        try:
            con.execute(q)
            ok(False, msg + " (no falló)")
        except clase:
            ok(True, msg)
        except Exception as e:  # noqa: BLE001
            ok(False, f"{msg} (falló con {type(e).__name__}: {e})")

    falla("DELETE FROM servicio_tecnico.casos", pgerr.InsufficientPrivilege, "la cuenta no puede borrar casos")
    falla("DELETE FROM servicio_tecnico.historial", pgerr.InsufficientPrivilege, "la cuenta no puede borrar el historial")
    falla("SELECT * FROM inventario.productos", pgerr.InsufficientPrivilege, "la cuenta no puede leer las tablas del inventario")
    falla("UPDATE comun.usuarios SET rol = 'admin'", pgerr.InsufficientPrivilege, "la cuenta no puede modificar usuarios")
    falla("INSERT INTO servicio_tecnico.casos(cliente_id, tipo_atencion, fecha, estado, creado_por) VALUES (1, 'servicio', '2026-01-01', 'inventado', 1)",
          (pgerr.CheckViolation, pgerr.ForeignKeyViolation), "la base rechaza estados inventados")
    ok(con.execute("SELECT servicio_tecnico.norm('Láser Ñandú ÓPTICO')").fetchone()[0] == "laser nandu optico",
       "la función norm quita tildes y mayúsculas")
    con.close()
    adm.close()
    print("\nRESULTADO:", "TODO CORRECTO" if not fallos else f"{len(fallos)} FALLO(S): {fallos}")
    return 1 if fallos else 0


if __name__ == "__main__":
    codigo = 1
    try:
        codigo = main()
    except SystemExit as e:
        codigo = 1
        print(e)
    except Exception as e:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        print("\nLa verificación se interrumpió:", e)
    finally:
        limpiar()
    sys.exit(codigo)
