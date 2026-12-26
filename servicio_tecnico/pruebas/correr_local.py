#!/usr/bin/env python3
"""Ejecuta los escenarios de la API sobre SQLite con un sustituto de psycopg (solo para desarrollo).
    PYTHONPATH=pruebas/sustituto python3 pruebas/correr_local.py
No sustituye a probar.py, que usa PostgreSQL de verdad."""
import os, sqlite3, sys, tempfile
RUTA = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(RUTA)); sys.path.insert(0, RUTA)
db = os.path.join(tempfile.mkdtemp(), "prueba.db")
os.environ["SHIM_DB"] = db
con = sqlite3.connect(db); con.executescript(open(os.path.join(RUTA, "esquema_sqlite.sql"), encoding="utf-8").read()); con.commit()
import app as A
import escenarios
from werkzeug.security import generate_password_hash
fallos = []
def ok(c, m):
    print(("OK    " if c else "FALLA ") + m)
    if not c: fallos.append(m)
def sql(q, p=None):
    q = q.replace("servicio_tecnico.", "").replace("comun.", "").replace("%s", "?")
    c = sqlite3.connect(db); r = c.execute(q, p or ()).fetchone(); c.commit(); c.close()
    return r[0] if r else None
def usuario(u, nombre, rol, codigo):
    c = sqlite3.connect(db)
    i = c.execute("INSERT INTO usuarios(usuario, nombre, clave_hash, rol) VALUES (?,?,?,'editor')", (u, nombre, generate_password_hash(escenarios.CLAVE))).lastrowid
    if rol: c.execute("INSERT INTO personal(usuario_id, rol, codigo, activo) VALUES (?,?,?,1)", (i, rol, codigo))
    c.commit(); c.close(); return i
escenarios.correr(A, ok, sql, usuario)
print("\nRESULTADO:", "TODO CORRECTO" if not fallos else f"{len(fallos)} FALLO(S): {fallos}")
sys.exit(1 if fallos else 0)
