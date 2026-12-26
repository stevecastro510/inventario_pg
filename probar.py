#!/usr/bin/env python3
"""Verificación de la versión PostgreSQL.

    docker compose --profile prueba run --rm verificar

Crea una base temporal ("inventario_prueba") con el mismo esquema, ejecuta la aplicación
contra ella (flujos de pantalla, roles, stock, préstamos, usuarios) y prueba directamente
las reglas de la base (stock negativo, permisos por rol, función registrar_movimiento).
Al terminar borra la base temporal. No toca los datos reales.
"""
import io
import os
import re
import sys

import psycopg
from psycopg import errors as pgerr

HOST = os.environ.get("PGHOST", "db")
ADMIN_PW = os.environ["DB_ADMIN_PASSWORD"]
APP_PW = os.environ["DB_APP_PASSWORD"]
BD = "inventario_prueba"
RUTA = os.path.dirname(os.path.abspath(__file__))
CLAVE_EXT = "prueba_ext_Clave1"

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
            con.execute("DROP ROLE IF EXISTS prueba_ext")
    except Exception as e:  # noqa: BLE001
        print("Aviso al limpiar:", e)


def main():
    # ------------------------------------------------------------ base temporal
    with admin("inventario") as con:
        con.execute(f"DROP DATABASE IF EXISTS {BD} WITH (FORCE)")
        con.execute("DROP ROLE IF EXISTS prueba_ext")
        con.execute(f"CREATE DATABASE {BD}")
    adm = admin(BD)
    for nombre in ("02_esquema.sql", "03_permisos.sql"):
        with open(os.path.join(RUTA, "db", "init", nombre), encoding="utf-8") as f:
            adm.execute(f.read())
    ok(True, "esquema y permisos se crean sin errores")

    os.environ.update(PGHOST=HOST, PGDATABASE=BD, PGUSER="inventario_app", PGPASSWORD=APP_PW,
                      INVENTARIO_DATOS="/tmp/prueba_datos", INVENTARIO_SECRET="clave-de-prueba-" * 3)
    sys.path.insert(0, RUTA)
    import app as A
    from PIL import Image
    from werkzeug.security import generate_password_hash

    with A.conectar() as con:
        for u, r in (("admin", "admin"), ("edita", "editor"), ("lee", "lector")):
            con.execute("INSERT INTO usuarios(usuario, nombre, clave_hash, rol) VALUES (%s, %s, %s, %s)",
                        (u, u.title(), generate_password_hash("clave12345"), r))

    def escalar(sql, params=None):
        return adm.execute(sql, params).fetchone()[0]

    def tok(c, url="/productos"):
        return re.search(r'name="csrf" value="(\w+)"', c.get(url).text).group(1)

    def cliente(usuario):
        c = A.app.test_client()
        t = tok(c, "/login")
        r = c.post("/login", data={"usuario": usuario, "clave": "clave12345", "csrf": t})
        assert r.status_code == 302, f"login de {usuario} falló ({r.status_code})"
        return c

    # ------------------------------------------------------------ acceso
    anon = A.app.test_client()
    ok(anon.get("/productos").status_code == 302, "sin sesión redirige al login")
    ok(anon.post("/login", data={"usuario": "admin", "clave": "x", "csrf": "x"}).status_code == 400,
       "POST sin CSRF válido se rechaza")
    c = cliente("edita")

    # ------------------------------------------------------------ crear productos
    def crear(**datos):
        t = tok(c, "/productos/nuevo")
        base = {"csrf": t, "categoria": "Proyector Multimedia", "subtipo": "Láser", "marca": "Epson",
                "modelo": "EB-L200SW", "ubicacion": "Almacén - Equipos", "condicion": "Nuevo en caja", "cantidad": "7"}
        base.update(datos)
        return c.post("/productos/nuevo", data=base, content_type="multipart/form-data", follow_redirects=True)

    buf = io.BytesIO()
    Image.new("RGB", (1200, 800), "navy").save(buf, "PNG")
    buf.seek(0)
    r = crear(foto=(buf, "f.png"))
    ok("Producto creado" in r.text and "7 en stock" in r.text, "crea producto con stock inicial")
    pid = int(re.search(r"/productos/(\d+)/editar", r.text).group(1))
    eid = int(re.search(r"/existencias/(\d+)/mover", r.text).group(1))
    ok(re.search(r"\d{2}/\d{2}/\d{4} \d{2}:\d{2}", r.text) is not None, "fechas con zona horaria se muestran bien")
    ok(len([f for f in os.listdir(A.FOTOS) if f.startswith(f"p{pid}_")]) == 1, "foto guardada")

    r = crear(marca="epson", modelo="EB-X", categoria="Prueba", subtipo="", cantidad="0", en_remate="1")
    ok("Producto creado" in r.text, "crea producto sin stock (marca en minúsculas)")
    ok(escalar("SELECT COUNT(*) FROM inventario.marcas WHERE lower(nombre) = 'epson'") == 1,
       "la marca 'epson' reutiliza 'Epson' sin duplicar")
    r = crear(modelo="", categoria="", marca="")
    ok("obligatorio" in r.text or "Indica" in r.text, "validación del formulario")

    adm.execute("""INSERT INTO inventario.productos(categoria_id, marca_id, modelo)
                   SELECT p.categoria_id, p.marca_id, 'LOTE-' || g
                     FROM inventario.productos p, generate_series(1, 90) AS g WHERE p.id = %s""", (pid,))

    # ------------------------------------------------------------ consultas
    r = c.get("/productos?q=laser epson")
    ok("EB-L200SW" in r.text, "búsqueda sin tildes: 'laser epson' encuentra el Láser")
    ok(c.get("/productos?q=100%25_x").status_code == 200, "buscar con % y _ no rompe la consulta")
    r = c.get("/productos?pagina=3")
    ok("Página 3 de" in r.text, "paginación")
    ok(c.get("/productos?stock=con").status_code == 200 and c.get("/productos?stock=sin").status_code == 200
       and c.get("/productos?stock=prestado").status_code == 200, "filtros de stock")
    ok(c.get("/productos?ubicacion=Almac%C3%A9n+-+Equipos&condicion=Nuevo+en+caja&orden=stock").status_code == 200,
       "filtros de ubicación, condición y orden")
    ok(c.get("/productos?remate=1").text.count('class="chip remate"') == 1, "filtro de remate")
    for orden in ("categoria", "marca", "modelo", "stock", "reciente"):
        ok(c.get(f"/productos?orden={orden}").status_code == 200, f"orden por {orden}")
    r = c.get("/exportar.xlsx?q=epson")
    ok(r.status_code == 200 and r.data[:2] == b"PK", "exporta a xlsx")

    # ------------------------------------------------------------ movimientos
    t = tok(c, f"/productos/{pid}")

    def mover(**d):
        d.setdefault("csrf", t)
        return c.post(f"/existencias/{eid}/mover", data=d, follow_redirects=True)

    def stock():
        return escalar("SELECT COALESCE(SUM(cantidad), 0) FROM inventario.movimientos WHERE existencia_id = %s", (eid,))

    s0 = stock()
    ok(s0 == 7, f"stock inicial 7 ({s0})")
    r = mover(accion="salida", cantidad="999", nota="x")
    ok("No hay suficiente stock" in r.text and stock() == s0, "salida mayor al stock se rechaza")
    r = mover(accion="salida", cantidad="1", nota="")
    ok("Escribe una nota" in r.text and stock() == s0, "salida sin motivo se rechaza")
    mover(accion="entrada", cantidad="3", nota="compra")
    ok(stock() == s0 + 3, "entrada suma")
    mover(accion="salida", cantidad="2", nota="proyecto X")
    ok(stock() == s0 + 1, "salida resta")
    r = mover(accion="prestamo", cantidad="2", destinatario="Cliente A", nota="")
    ok(stock() == s0 - 1 and "Cliente A" in r.text, "préstamo resta y aparece abierto")
    ok(c.get("/prestamos").text.count("Cliente A") >= 1, "pantalla de préstamos lista el préstamo")
    prid = escalar("SELECT id FROM inventario.prestamos WHERE fecha_devolucion IS NULL")
    c.post(f"/prestamos/{prid}/devolver", data={"csrf": t}, follow_redirects=True)
    ok(stock() == s0 + 1, "devolución repone stock")
    r = c.post(f"/prestamos/{prid}/devolver", data={"csrf": t}, follow_redirects=True)
    ok(stock() == s0 + 1 and "ya estaba devuelto" in r.text, "no se devuelve dos veces")
    ok(c.get("/prestamos?ver=devueltos").status_code == 200, "lista de préstamos devueltos")
    mover(accion="ajuste", cantidad="4", nota="conteo físico")
    ok(stock() == 4, "ajuste deja el conteo real")
    r = c.get("/movimientos")
    ok("Ajuste" in r.text and "Edita" in r.text, "los movimientos registran al usuario")
    ok(c.get("/movimientos?tipo=salida").status_code == 200, "filtro de movimientos")

    # ------------------------------------------------------------ edición
    t2 = tok(c, f"/productos/{pid}/editar")
    r = c.post(f"/productos/{pid}/editar", data={"csrf": t2, "categoria": "Proyector Multimedia", "marca": "Epson",
               "modelo": "EB-L200SW-2", "costo_aprox": "1234,5"}, content_type="multipart/form-data", follow_redirects=True)
    ok("Cambios guardados" in r.text and "EB-L200SW-2" in r.text, "edita producto")
    ok(float(escalar("SELECT costo_aprox FROM inventario.productos WHERE id = %s", (pid,))) == 1234.50, "costo guardado")
    ok(c.get("/revision").status_code == 200, "pantalla por revisar")

    # ------------------------------------------------------------ roles
    ok(c.post(f"/productos/{pid}/eliminar", data={"csrf": t2}).status_code == 403, "editor no puede eliminar")
    ok(c.get("/usuarios").status_code == 403, "editor no ve usuarios")
    lec = cliente("lee")
    tl = tok(lec)
    ok(lec.post(f"/existencias/{eid}/mover", data={"csrf": tl, "accion": "entrada", "cantidad": "1"}).status_code == 403,
       "lector no puede registrar movimientos")
    ok(lec.get("/productos/nuevo").status_code == 403, "lector no puede crear productos")
    ok("Registrar movimiento" not in lec.get(f"/productos/{pid}").text, "lector no ve botones de edición")

    # ------------------------------------------------------------ administración
    a = cliente("admin")
    ta = tok(a)
    ok(a.get("/usuarios").status_code == 200, "admin ve usuarios")
    r = a.post("/usuarios", data={"csrf": ta, "usuario": "nuevo", "nombre": "Nuevo U", "rol": "lector", "clave": "corta"},
               follow_redirects=True)
    ok("al menos 8" in r.text, "contraseña corta rechazada")
    r = a.post("/usuarios", data={"csrf": ta, "usuario": "nuevo", "nombre": "Nuevo U", "rol": "lector", "clave": "largaclave1"},
               follow_redirects=True)
    ok("creado" in r.text, "crea usuario")
    r = a.post("/usuarios", data={"csrf": ta, "usuario": "nuevo", "nombre": "Otro", "rol": "lector", "clave": "largaclave1"},
               follow_redirects=True)
    ok("Ya existe" in r.text, "usuario duplicado rechazado")
    uid_admin = escalar("SELECT id FROM comun.usuarios WHERE usuario = 'admin'")
    r = a.post(f"/usuarios/{uid_admin}", data={"csrf": ta, "rol": "lector", "nombre": "Admin"}, follow_redirects=True)
    ok("al menos un administrador" in r.text, "no se puede quitar al último administrador")
    for ruta in ("/cuenta", "/revision", "/productos/nuevo", "/prestamos", "/movimientos"):
        ok(a.get(ruta).status_code == 200, f"{ruta} carga")
    ok(a.get("/productos/99999999").status_code == 404, "404 limpio")

    # ------------------------------------------------------------ reglas de la base (directo)
    app_con = psycopg.connect(host=HOST, dbname=BD, user="inventario_app", password=APP_PW, autocommit=True)

    def falla(sql, params, clase, msg):
        try:
            app_con.execute(sql, params)
            ok(False, msg + " (no falló)")
        except clase:
            ok(True, msg)
        except Exception as e:  # noqa: BLE001
            ok(False, f"{msg} (falló con {type(e).__name__}: {e})")

    ins = "INSERT INTO inventario.movimientos(existencia_id, tipo, cantidad) VALUES (%s, %s, %s)"
    falla(ins, (eid, "salida", -999), pgerr.RaiseException, "la base impide stock negativo aunque se inserte directo")
    falla(ins, (eid, "entrada", -1), pgerr.CheckViolation, "la base rechaza una entrada con cantidad negativa")
    falla("DELETE FROM inventario.movimientos WHERE existencia_id = %s", (eid,), pgerr.InsufficientPrivilege,
          "la aplicación no puede borrar movimientos")
    falla("UPDATE inventario.movimientos SET cantidad = 99 WHERE existencia_id = %s", (eid,), pgerr.InsufficientPrivilege,
          "la aplicación no puede modificar movimientos")

    adm.execute(f"CREATE ROLE prueba_ext LOGIN PASSWORD '{CLAVE_EXT}' IN ROLE rol_movimientos")
    ext = psycopg.connect(host=HOST, dbname=BD, user="prueba_ext", password=CLAVE_EXT, autocommit=True)

    def ext_falla(sql, params, clase, msg):
        try:
            ext.execute(sql, params)
            ok(False, msg + " (no falló)")
        except clase:
            ok(True, msg)
        except Exception as e:  # noqa: BLE001
            ok(False, f"{msg} (falló con {type(e).__name__}: {e})")

    fila = ext.execute("SELECT stock FROM inventario.v_existencias WHERE existencia_id = %s", (eid,)).fetchone()
    ok(fila is not None and fila[0] == 4, "otro programa lee el stock en la vista v_existencias")
    ok(ext.execute("SELECT COUNT(*) FROM inventario.v_productos").fetchone()[0] >= 92, "otro programa lee v_productos")
    ok(ext.execute("SELECT COUNT(*) FROM comun.v_usuarios").fetchone()[0] >= 3, "otro programa lee v_usuarios")
    ext_falla("SELECT * FROM inventario.productos", None, pgerr.InsufficientPrivilege,
              "otro programa no puede leer las tablas directamente")
    ext_falla("SELECT clave_hash FROM comun.usuarios", None, pgerr.InsufficientPrivilege,
              "otro programa no puede ver las claves de los usuarios")
    ext_falla(ins, (eid, "salida", -1), pgerr.InsufficientPrivilege, "otro programa no puede insertar movimientos directamente")
    mov_id = ext.execute("SELECT inventario.registrar_movimiento(%s, 'salida', 1, NULL, %s, 'reporte_servicio', 'ST-2026-0001')",
                         (eid, "repuesto usado en reporte")).fetchone()[0]
    ok(stock() == 3, "registrar_movimiento descuenta el stock")
    fila = adm.execute("SELECT cantidad, referencia_tipo, referencia_id FROM inventario.movimientos WHERE id = %s",
                       (mov_id,)).fetchone()
    ok(fila == (-1, "reporte_servicio", "ST-2026-0001"), "el movimiento queda ligado al reporte de origen")
    ext_falla("SELECT inventario.registrar_movimiento(%s, 'salida', 50)", (eid,), pgerr.RaiseException,
              "registrar_movimiento rechaza sacar más de lo que hay")
    r = a.get(f"/productos/{pid}")
    ok("reporte_servicio" in r.text and "ST-2026-0001" in r.text, "la ficha muestra la referencia al reporte")

    # ------------------------------------------------------------ eliminar (en cascada)
    r = a.post(f"/productos/{pid}/eliminar", data={"csrf": ta}, follow_redirects=True)
    ok("Producto eliminado" in r.text, "admin elimina producto")
    ok(escalar("SELECT COUNT(*) FROM inventario.movimientos WHERE existencia_id = %s", (eid,)) == 0,
       "al eliminar un producto se borran sus movimientos (cascada)")

    app_con.close()
    ext.close()
    adm.close()
    print("\nRESULTADO:", "TODO CORRECTO" if not fallos else f"{len(fallos)} FALLO(S): {fallos}")
    return 1 if fallos else 0


if __name__ == "__main__":
    codigo = 1
    try:
        codigo = main()
    except Exception as e:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        print("\nLa verificación se interrumpió:", e)
    finally:
        limpiar()
    sys.exit(codigo)
