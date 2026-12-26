"""Servidor de desarrollo con datos de ejemplo (SQLite + sustituto de psycopg) para probar la PWA.
    python3 pruebas/servidor_pwa_prueba.py     # http://127.0.0.1:8801  (usuarios jefe1, tec1, tec2; clave clave12345)
    python3 pruebas/e2e_pwa.py                 # prueba con un navegador móvil automatizado (requiere playwright)"""
import os, sqlite3, sys, tempfile
AQUI = os.path.dirname(os.path.abspath(__file__))
SUSTITUTO = os.path.join(AQUI, "sustituto")
RAIZ = os.path.dirname(AQUI)
sys.path.insert(0, SUSTITUTO); sys.path.insert(0, RAIZ)
db = os.path.join(tempfile.gettempdir(), "pwa_prueba.db")
if os.path.exists(db): os.remove(db)
os.environ["SHIM_DB"] = db
con = sqlite3.connect(db)
con.executescript(open(os.path.join(AQUI, "esquema_sqlite.sql"), encoding="utf-8").read())
from werkzeug.security import generate_password_hash
h = generate_password_hash("clave12345")
for u, n, r, c in (("jefe1", "Jefa Rojas", "jefe", "J-01"), ("tec1", "Juan Pérez", "tecnico", "T-05"), ("tec2", "Luis Mora", "tecnico", "T-07")):
    i = con.execute("INSERT INTO usuarios(usuario, nombre, clave_hash, rol) VALUES (?,?,?,'editor')", (u, n, h)).lastrowid
    con.execute("INSERT INTO personal(usuario_id, rol, codigo, activo) VALUES (?,?,?,1)", (i, r, c))
con.execute("INSERT INTO clientes(razon_social, ruc, direccion, telefono) VALUES ('Access Telecom S.A.C.', '20522885925', 'Av. Simón Bolívar 524', '998156980')")
con.commit(); con.close()
import app as A
A.app.run(host="127.0.0.1", port=8801, threaded=True)
