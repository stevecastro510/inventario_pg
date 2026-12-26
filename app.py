#!/usr/bin/env python3
"""Inventario de almacén: aplicación web interna.

    python app.py                          -> inicia el servidor
    python app.py crear-usuario NOMBRE ROL -> crea un usuario (ROL: admin, editor o lector)
"""
import io
import os
import secrets
import sys
import time
import unicodedata
from contextlib import contextmanager
from datetime import datetime
from functools import wraps
from zoneinfo import ZoneInfo

import psycopg
from psycopg import errors as pgerr
from psycopg.rows import dict_row

from flask import (Flask, abort, flash, g, redirect, render_template, request,
                   send_file, send_from_directory, session, url_for)
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from PIL import Image
from werkzeug.security import check_password_hash, generate_password_hash

BASE = os.path.dirname(os.path.abspath(__file__))
DATOS = os.environ.get("INVENTARIO_DATOS", os.path.join(BASE, "datos"))
FOTOS = os.path.join(DATOS, "fotos")
ZONA = ZoneInfo(os.environ.get("INVENTARIO_TZ", "America/Lima"))
os.makedirs(FOTOS, exist_ok=True)
# La conexión a PostgreSQL se configura con las variables estándar de libpq:
# PGHOST, PGPORT, PGDATABASE, PGUSER, PGPASSWORD (las define docker-compose).

ROLES = {"lector": 0, "editor": 1, "admin": 2}
CONDICIONES = ["Nuevo en caja", "Nuevo", "En caja", "Embalado", "Sin caja", "Usado", "Sin especificar"]
POR_PAGINA = 40


def _clave_secreta():
    if os.environ.get("INVENTARIO_SECRET"):
        return os.environ["INVENTARIO_SECRET"]
    ruta = os.path.join(DATOS, "secret.key")
    if not os.path.exists(ruta):
        with open(ruta, "w") as f:
            f.write(secrets.token_hex(32))
    with open(ruta) as f:
        return f.read().strip()


app = Flask(__name__)
app.config.update(
    SECRET_KEY=_clave_secreta(),
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    MAX_CONTENT_LENGTH=10 * 1024 * 1024,
)


# ---------------------------------------------------------------- base de datos
def normalizar(texto):
    texto = unicodedata.normalize("NFD", str(texto or "").lower())
    return "".join(c for c in texto if unicodedata.category(c) != "Mn")


def _escapar_like(texto):
    return texto.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def conectar():
    return psycopg.connect("", row_factory=dict_row, options="-c search_path=inventario,comun")


def db():
    if "db" not in g:
        g.db = conectar()
    return g.db


@app.teardown_appcontext
def cerrar_db(_):
    con = g.pop("db", None)
    if con is not None:
        con.close()


def consultar(sql, params=None):
    """Devuelve todas las filas (como diccionarios)."""
    with db().cursor() as cur:
        cur.execute(sql, params or None)
        return cur.fetchall()


def uno(sql, params=None):
    """Devuelve una fila (diccionario) o None."""
    with db().cursor() as cur:
        cur.execute(sql, params or None)
        return cur.fetchone()


def escalar(sql, params=None):
    fila = uno(sql, params)
    return None if fila is None else next(iter(fila.values()))


def ejecutar(sql, params=None):
    with db().cursor() as cur:
        cur.execute(sql, params or None)
        return cur.rowcount


@contextmanager
def transaccion():
    """Agrupa varias escrituras: todo se guarda o nada. La regla de stock la hace cumplir la base."""
    con = db()
    try:
        yield con
        con.commit()
    except Exception:
        con.rollback()
        raise


# ---------------------------------------------------------------- sesión, roles y CSRF
def token_csrf():
    if "csrf" not in session:
        session["csrf"] = secrets.token_hex(16)
    return session["csrf"]


app.jinja_env.globals["csrf_token"] = token_csrf
app.jinja_env.globals["CONDICIONES"] = CONDICIONES


@app.template_filter("fecha")
def filtro_fecha(valor):
    if not valor:
        return ""
    if isinstance(valor, datetime):
        if valor.tzinfo is not None:
            valor = valor.astimezone(ZONA)
        return valor.strftime("%d/%m/%Y %H:%M")
    return str(valor)


def puede(rol_minimo):
    return g.user is not None and ROLES[g.user["rol"]] >= ROLES[rol_minimo]


app.jinja_env.globals["puede"] = puede


def requiere(rol):
    def deco(fn):
        @wraps(fn)
        def interior(*a, **k):
            if not puede(rol):
                abort(403)
            return fn(*a, **k)
        return interior
    return deco


@app.before_request
def antes():
    g.user = None
    if session.get("uid"):
        g.user = uno("SELECT * FROM usuarios WHERE id=%s AND activo=1", (session["uid"],))
    if request.endpoint in (None, "static"):
        return
    if request.method == "POST":
        esperado = session.get("csrf")
        if not esperado or not secrets.compare_digest(request.form.get("csrf", "").encode(), esperado.encode()):
            abort(400, "La sesión expiró. Recarga la página e inténtalo de nuevo.")
    if g.user is None and request.endpoint != "login":
        siguiente = request.full_path.rstrip("?") if request.method == "GET" else None
        return redirect(url_for("login", next=siguiente))


@app.errorhandler(403)
@app.errorhandler(400)
@app.errorhandler(404)
def error(e):
    mensajes = {403: "No tienes permiso para hacer esto.", 404: "No encontramos esa página."}
    return render_template("error.html", codigo=e.code,
                           mensaje=mensajes.get(e.code) or getattr(e, "description", "Solicitud no válida.")), e.code


_intentos = {}


def _limite_login():
    ip = request.remote_addr
    n, desde = _intentos.get(ip, (0, time.time()))
    if time.time() - desde > 600:
        n, desde = 0, time.time()
    return n, desde, ip


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        n, desde, ip = _limite_login()
        if n >= 8:
            abort(400, "Demasiados intentos fallidos. Espera unos minutos.")
        u = uno("SELECT * FROM usuarios WHERE usuario=%s AND activo=1",
                (request.form.get("usuario", "").strip().lower(),))
        if u and check_password_hash(u["clave_hash"], request.form.get("clave", "")):
            _intentos.pop(ip, None)
            session.clear()
            session["uid"] = u["id"]
            session.permanent = False
            sig = request.args.get("next") or ""
            return redirect(sig if sig.startswith("/") and not sig.startswith("//") else url_for("productos"))
        _intentos[ip] = (n + 1, desde)
        flash("Usuario o contraseña incorrectos.", "error")
    return render_template("login.html")


@app.post("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))


@app.route("/cuenta", methods=["GET", "POST"])
def cuenta():
    if request.method == "POST":
        actual, nueva = request.form.get("actual", ""), request.form.get("nueva", "")
        if not check_password_hash(g.user["clave_hash"], actual):
            flash("La contraseña actual no es correcta.", "error")
        elif len(nueva) < 8:
            flash("La contraseña nueva debe tener al menos 8 caracteres.", "error")
        else:
            ejecutar("UPDATE usuarios SET clave_hash=%s WHERE id=%s",
                     (generate_password_hash(nueva), g.user["id"]))
            db().commit()
            flash("Contraseña actualizada.", "ok")
            return redirect(url_for("cuenta"))
    return render_template("cuenta.html")


# ---------------------------------------------------------------- consultas
SELECT_PRODUCTOS = """
SELECT p.id, p.modelo, p.subtipo, p.numero_parte, p.foto, p.en_remate, p.revisar,
       p.costo_aprox, p.descripcion, p.categoria_id, p.marca_id,
       c.nombre AS categoria, m.nombre AS marca,
       COALESCE((SELECT SUM(mv.cantidad) FROM movimientos mv
                 JOIN existencias e ON e.id = mv.existencia_id
                 WHERE e.producto_id = p.id), 0) AS stock,
       COALESCE((SELECT SUM(pr.cantidad) FROM prestamos pr
                 JOIN existencias e ON e.id = pr.existencia_id
                 WHERE e.producto_id = p.id AND pr.fecha_devolucion IS NULL), 0) AS prestado,
       (SELECT string_agg(DISTINCT e.ubicacion, ',' ORDER BY e.ubicacion) FROM existencias e
        WHERE e.producto_id = p.id) AS ubicaciones
FROM productos p
LEFT JOIN categorias c ON c.id = p.categoria_id
LEFT JOIN marcas m ON m.id = p.marca_id
"""

ORDENES = {
    "categoria": "lower(categoria), lower(marca), lower(modelo), id",
    "marca": "lower(marca), lower(modelo), id",
    "modelo": "lower(modelo), id",
    "stock": "stock DESC, lower(marca), lower(modelo), id",
    "reciente": "id DESC",
}


def consulta_productos(args, paginar=True):
    where, params = [], []
    for palabra in normalizar(args.get("q", "")).split():
        where.append("norm(concat_ws(' ', c.nombre, p.subtipo, m.nombre, p.modelo, p.numero_parte, p.descripcion)) LIKE %s")
        params.append(f"%{_escapar_like(palabra)}%")
    if args.get("marca", "").isdigit():
        where.append("p.marca_id = %s")
        params.append(int(args["marca"]))
    if args.get("categoria", "").isdigit():
        where.append("p.categoria_id = %s")
        params.append(int(args["categoria"]))
    if args.get("ubicacion"):
        where.append("EXISTS (SELECT 1 FROM existencias x WHERE x.producto_id = p.id AND x.ubicacion = %s)")
        params.append(args["ubicacion"])
    if args.get("condicion"):
        where.append("EXISTS (SELECT 1 FROM existencias x WHERE x.producto_id = p.id AND x.condicion = %s)")
        params.append(args["condicion"])
    if args.get("remate"):
        where.append("p.en_remate = 1")
    sql = SELECT_PRODUCTOS + (" WHERE " + " AND ".join(where) if where else "")

    externo = {"con": "stock > 0", "sin": "stock <= 0", "prestado": "prestado > 0"}.get(args.get("stock"))
    base = f"SELECT * FROM ({sql}) AS t" + (f" WHERE {externo}" if externo else "")
    total = escalar(f"SELECT COUNT(*) FROM ({base}) AS c", params)
    base += " ORDER BY " + ORDENES.get(args.get("orden"), ORDENES["categoria"])
    if not paginar:
        return consultar(base, params), total
    pagina = int(args["pagina"]) if str(args.get("pagina", "")).isdigit() and int(args["pagina"]) > 0 else 1
    filas = consultar(base + " LIMIT %s OFFSET %s", params + [POR_PAGINA, (pagina - 1) * POR_PAGINA])
    return filas, total


def resumen():
    return uno("""
        SELECT (SELECT COUNT(*) FROM productos) AS productos,
               (SELECT COALESCE(SUM(cantidad), 0) FROM movimientos) AS unidades,
               (SELECT COUNT(*) FROM (SELECT p.id FROM productos p
                  LEFT JOIN existencias e ON e.producto_id = p.id
                  LEFT JOIN movimientos m ON m.existencia_id = e.id
                  GROUP BY p.id HAVING COALESCE(SUM(m.cantidad), 0) <= 0) AS s) AS sin_stock,
               (SELECT COALESCE(SUM(cantidad), 0) FROM prestamos WHERE fecha_devolucion IS NULL) AS prestadas,
               (SELECT COUNT(*) FROM productos WHERE revisar = 1) AS por_revisar
    """)


def lista_filtros():
    return dict(
        marcas=consultar("SELECT id, nombre FROM marcas ORDER BY lower(nombre)"),
        categorias=consultar("SELECT id, nombre FROM categorias ORDER BY lower(nombre)"),
        ubicaciones=[r["ubicacion"] for r in consultar("SELECT DISTINCT ubicacion FROM existencias ORDER BY 1")],
    )


@app.route("/")
def inicio():
    return redirect(url_for("productos"))


@app.route("/productos")
def productos():
    filas, total = consulta_productos(request.args)
    pagina = int(request.args["pagina"]) if request.args.get("pagina", "").isdigit() and int(request.args["pagina"]) > 0 else 1
    paginas = max(1, -(-total // POR_PAGINA))
    sin_pagina = {k: v for k, v in request.args.items() if k != "pagina" and v}
    return render_template("productos.html", filas=filas, total=total, pagina=pagina, paginas=paginas,
                           sin_pagina=sin_pagina, res=resumen(), **lista_filtros())


@app.route("/fotos/<path:archivo>")
def foto(archivo):
    return send_from_directory(FOTOS, archivo, max_age=86400)


# ---------------------------------------------------------------- ficha del producto
def stock_de(existencia_id):
    return escalar("SELECT COALESCE(SUM(cantidad), 0) FROM movimientos WHERE existencia_id = %s",
                   (existencia_id,))


@app.route("/productos/<int:pid>")
def producto(pid):
    p = uno(SELECT_PRODUCTOS + " WHERE p.id = %s", (pid,))
    if p is None:
        abort(404)
    existencias = consultar("""
        SELECT e.*, COALESCE((SELECT SUM(cantidad) FROM movimientos WHERE existencia_id = e.id), 0) AS stock
        FROM existencias e WHERE e.producto_id = %s ORDER BY e.ubicacion, e.condicion""", (pid,))
    prestamos = consultar("""
        SELECT pr.*, e.condicion, e.ubicacion, u.nombre AS quien
        FROM prestamos pr JOIN existencias e ON e.id = pr.existencia_id
        LEFT JOIN usuarios u ON u.id = pr.usuario_id
        WHERE e.producto_id = %s AND pr.fecha_devolucion IS NULL ORDER BY pr.fecha_salida""", (pid,))
    historial = consultar("""
        SELECT mv.*, e.condicion, e.ubicacion, u.nombre AS quien
        FROM movimientos mv JOIN existencias e ON e.id = mv.existencia_id
        LEFT JOIN usuarios u ON u.id = mv.usuario_id
        WHERE e.producto_id = %s ORDER BY mv.id DESC LIMIT 40""", (pid,))
    return render_template("producto.html", p=p, existencias=existencias, prestamos=prestamos,
                           historial=historial, ubicaciones=lista_filtros()["ubicaciones"])


def _movimiento(existencia_id, tipo, cantidad, nota=None):
    ejecutar("INSERT INTO movimientos(existencia_id, tipo, cantidad, usuario_id, nota) VALUES (%s, %s, %s, %s, %s)",
             (existencia_id, tipo, cantidad, g.user["id"], nota or None))


@app.post("/existencias/<int:eid>/mover")
@requiere("editor")
def mover(eid):
    f = request.form
    accion = f.get("accion")
    nota = f.get("nota", "").strip()
    try:
        cantidad = int(f.get("cantidad", ""))
    except ValueError:
        cantidad = -1
    exis = uno("SELECT * FROM existencias WHERE id = %s", (eid,))
    if exis is None:
        abort(404)
    destino = redirect(url_for("producto", pid=exis["producto_id"]))

    if accion not in ("entrada", "salida", "prestamo", "ajuste") or cantidad < 0 or (cantidad == 0 and accion != "ajuste"):
        flash("Indica una cantidad válida (entero mayor que cero).", "error")
        return destino
    if accion in ("salida", "ajuste") and not nota:
        flash("Escribe una nota: el motivo de la salida o del ajuste.", "error")
        return destino
    if accion == "prestamo" and not f.get("destinatario", "").strip():
        flash("Indica a quién se presta el equipo.", "error")
        return destino

    try:
        with transaccion():
            actual = stock_de(eid)
            if accion == "entrada":
                _movimiento(eid, "entrada", cantidad, nota)
                msg = f"Entrada registrada: +{cantidad}."
            elif accion == "ajuste":
                delta = cantidad - actual
                if delta == 0:
                    flash("El conteo coincide con el stock actual; no hay nada que ajustar.", "ok")
                    return destino
                _movimiento(eid, "ajuste", delta, f"Conteo real: {cantidad}. {nota}")
                msg = f"Stock ajustado a {cantidad}."
            else:
                if cantidad > actual:
                    flash(f"No hay suficiente stock: disponibles {actual}.", "error")
                    return destino
                if accion == "salida":
                    _movimiento(eid, "salida", -cantidad, nota)
                    msg = f"Salida registrada: -{cantidad}."
                else:
                    dest = f["destinatario"].strip()
                    _movimiento(eid, "prestamo", -cantidad, f"Préstamo a {dest}. {nota}".strip())
                    ejecutar("""INSERT INTO prestamos(existencia_id, cantidad, destinatario, usuario_id, nota)
                                VALUES (%s, %s, %s, %s, %s)""", (eid, cantidad, dest, g.user["id"], nota or None))
                    msg = f"Préstamo registrado a {dest}."
    except pgerr.RaiseException as e:  # la base rechazó el movimiento (p. ej. otra persona sacó stock a la vez)
        flash(e.diag.message_primary or "No se pudo registrar el movimiento.", "error")
        return destino
    flash(msg, "ok")
    return destino


@app.post("/productos/<int:pid>/existencias")
@requiere("editor")
def nueva_existencia(pid):
    cond = request.form.get("condicion", "").strip() or "Sin especificar"
    ubic = request.form.get("ubicacion", "").strip()
    if not ubic:
        flash("Indica la ubicación.", "error")
    else:
        try:
            ejecutar("INSERT INTO existencias(producto_id, condicion, ubicacion) VALUES (%s, %s, %s)", (pid, cond, ubic))
            db().commit()
            flash("Existencia agregada. Ahora puedes registrar una entrada.", "ok")
        except pgerr.UniqueViolation:
            db().rollback()
            flash("Ya existe esa combinación de condición y ubicación.", "error")
    return redirect(url_for("producto", pid=pid))


@app.post("/productos/<int:pid>/revisado")
@requiere("editor")
def revisado(pid):
    ejecutar("UPDATE productos SET revisar = 0 WHERE id = %s", (pid,))
    db().commit()
    flash("Marcado como revisado.", "ok")
    return redirect(request.form.get("volver") or url_for("producto", pid=pid))


# ---------------------------------------------------------------- crear / editar / eliminar
def _id_por_nombre(tabla, nombre):
    """Busca (sin distinguir mayúsculas) o crea una categoría/marca. 'tabla' es una constante del código."""
    nombre = " ".join(nombre.split())
    if not nombre:
        return None
    fila = uno(f"SELECT id FROM {tabla} WHERE lower(nombre) = lower(%s)", (nombre,))
    if fila:
        return fila["id"]
    return uno(f"INSERT INTO {tabla}(nombre) VALUES (%s) RETURNING id", (nombre,))["id"]


def _guardar_foto(archivo, pid):
    if not archivo or not archivo.filename:
        return None
    try:
        im = Image.open(archivo.stream).convert("RGB")
    except Exception:
        raise ValueError("El archivo de foto no es una imagen válida.")
    im.thumbnail((900, 900))
    nombre = f"p{pid}_{secrets.token_hex(3)}.jpg"
    im.save(os.path.join(FOTOS, nombre), "JPEG", quality=82, optimize=True)
    return nombre


def _borrar_foto(nombre):
    if nombre:
        try:
            os.remove(os.path.join(FOTOS, nombre))
        except OSError:
            pass


def _leer_formulario(f):
    modelo = f.get("modelo", "").strip()
    if not modelo:
        raise ValueError("El modelo es obligatorio (escribe S/M si no tiene).")
    costo = f.get("costo_aprox", "").strip().replace(",", ".")
    try:
        costo = float(costo) if costo else None
    except ValueError:
        raise ValueError("El costo debe ser un número.")
    return dict(modelo=modelo, subtipo=f.get("subtipo", "").strip() or None,
                numero_parte=f.get("numero_parte", "").strip() or None,
                descripcion=f.get("descripcion", "").strip() or None,
                costo_aprox=costo, en_remate=1 if f.get("en_remate") else 0)


@app.route("/productos/nuevo", methods=["GET", "POST"])
@requiere("editor")
def producto_nuevo():
    if request.method == "POST":
        f = request.form
        try:
            d = _leer_formulario(f)
            if not f.get("categoria", "").strip() or not f.get("marca", "").strip():
                raise ValueError("Indica la categoría y la marca.")
            ubic = f.get("ubicacion", "").strip()
            if not ubic:
                raise ValueError("Indica la ubicación.")
            cant = int(f.get("cantidad") or 0)
            if cant < 0:
                raise ValueError("La cantidad inicial no puede ser negativa.")
            with transaccion():
                cat, marca = _id_por_nombre("categorias", f["categoria"]), _id_por_nombre("marcas", f["marca"])
                pid = uno("""INSERT INTO productos(categoria_id, subtipo, marca_id, modelo, numero_parte, descripcion,
                             costo_aprox, en_remate, origen) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                             RETURNING id""",
                          (cat, d["subtipo"], marca, d["modelo"], d["numero_parte"], d["descripcion"],
                           d["costo_aprox"], d["en_remate"], ubic))["id"]
                eid = uno("INSERT INTO existencias(producto_id, condicion, ubicacion) VALUES (%s, %s, %s) RETURNING id",
                          (pid, f.get("condicion") or "Sin especificar", ubic))["id"]
                if cant:
                    _movimiento(eid, "entrada", cant, "Alta del producto")
                nombre = _guardar_foto(request.files.get("foto"), pid)
                if nombre:
                    ejecutar("UPDATE productos SET foto = %s WHERE id = %s", (nombre, pid))
            flash("Producto creado.", "ok")
            return redirect(url_for("producto", pid=pid))
        except ValueError as e:
            flash(str(e), "error")
    return render_template("producto_form.html", p=None, **lista_filtros())


@app.route("/productos/<int:pid>/editar", methods=["GET", "POST"])
@requiere("editor")
def producto_editar(pid):
    p = uno(SELECT_PRODUCTOS + " WHERE p.id = %s", (pid,))
    if p is None:
        abort(404)
    if request.method == "POST":
        f = request.form
        try:
            d = _leer_formulario(f)
            if not f.get("categoria", "").strip() or not f.get("marca", "").strip():
                raise ValueError("Indica la categoría y la marca.")
            with transaccion():
                cat, marca = _id_por_nombre("categorias", f["categoria"]), _id_por_nombre("marcas", f["marca"])
                foto_nueva = _guardar_foto(request.files.get("foto"), pid)
                ejecutar("""UPDATE productos SET categoria_id = %s, subtipo = %s, marca_id = %s, modelo = %s,
                            numero_parte = %s, descripcion = %s, costo_aprox = %s, en_remate = %s WHERE id = %s""",
                         (cat, d["subtipo"], marca, d["modelo"], d["numero_parte"], d["descripcion"],
                          d["costo_aprox"], d["en_remate"], pid))
                if foto_nueva:
                    ejecutar("UPDATE productos SET foto = %s WHERE id = %s", (foto_nueva, pid))
            if foto_nueva:
                _borrar_foto(p["foto"])
            flash("Cambios guardados.", "ok")
            return redirect(url_for("producto", pid=pid))
        except ValueError as e:
            flash(str(e), "error")
    return render_template("producto_form.html", p=p, **lista_filtros())


@app.post("/productos/<int:pid>/eliminar")
@requiere("admin")
def producto_eliminar(pid):
    p = uno("SELECT foto FROM productos WHERE id = %s", (pid,))
    if p is None:
        abort(404)
    ejecutar("DELETE FROM productos WHERE id = %s", (pid,))
    db().commit()
    _borrar_foto(p["foto"])
    flash("Producto eliminado.", "ok")
    return redirect(url_for("productos"))


# ---------------------------------------------------------------- préstamos, historial, revisión
@app.route("/prestamos")
def prestamos():
    ver = request.args.get("ver", "abiertos")
    filtro = "pr.fecha_devolucion IS NULL" if ver == "abiertos" else "pr.fecha_devolucion IS NOT NULL"
    filas = consultar(f"""
        SELECT pr.*, e.condicion, e.ubicacion, p.id AS pid, p.modelo, m.nombre AS marca, u.nombre AS quien
        FROM prestamos pr JOIN existencias e ON e.id = pr.existencia_id
        JOIN productos p ON p.id = e.producto_id LEFT JOIN marcas m ON m.id = p.marca_id
        LEFT JOIN usuarios u ON u.id = pr.usuario_id
        WHERE {filtro} ORDER BY pr.fecha_salida DESC LIMIT 300""")
    return render_template("prestamos.html", filas=filas, ver=ver)


@app.post("/prestamos/<int:prid>/devolver")
@requiere("editor")
def devolver(prid):
    with transaccion():
        pr = uno("SELECT * FROM prestamos WHERE id = %s FOR UPDATE", (prid,))
        if pr is None:
            abort(404)
        if pr["fecha_devolucion"]:
            flash("Ese préstamo ya estaba devuelto.", "error")
        else:
            ejecutar("UPDATE prestamos SET fecha_devolucion = now() WHERE id = %s", (prid,))
            _movimiento(pr["existencia_id"], "devolucion", pr["cantidad"], f"Devuelto por {pr['destinatario']}")
            flash("Devolución registrada; las unidades volvieron al stock.", "ok")
    return redirect(request.form.get("volver") or url_for("prestamos"))


@app.route("/movimientos")
def movimientos():
    tipo = request.args.get("tipo", "")
    donde, params = "", None
    if tipo in ("carga_inicial", "entrada", "salida", "prestamo", "devolucion", "ajuste"):
        donde, params = "WHERE mv.tipo = %s", [tipo]
    filas = consultar(f"""
        SELECT mv.*, e.condicion, e.ubicacion, p.id AS pid, p.modelo, m.nombre AS marca, u.nombre AS quien
        FROM movimientos mv JOIN existencias e ON e.id = mv.existencia_id
        JOIN productos p ON p.id = e.producto_id LEFT JOIN marcas m ON m.id = p.marca_id
        LEFT JOIN usuarios u ON u.id = mv.usuario_id
        {donde} ORDER BY mv.id DESC LIMIT 200""", params)
    return render_template("movimientos.html", filas=filas, tipo=tipo)


@app.route("/revision")
def revision():
    filas = consultar(SELECT_PRODUCTOS + " WHERE p.revisar = 1 ORDER BY lower(c.nombre), lower(p.modelo)")
    return render_template("revision.html", filas=filas)


# ---------------------------------------------------------------- exportar a Excel
@app.route("/exportar.xlsx")
def exportar():
    filas, _ = consulta_productos(request.args, paginar=False)
    wb = Workbook()
    ws = wb.active
    ws.title = "Inventario"
    cab = ["Categoría", "Subtipo", "Marca", "Modelo", "N° de parte", "Stock", "Prestado", "Ubicaciones",
           "En remate", "Costo aprox.", "Observaciones"]
    ws.append(cab)
    for r in filas:
        ws.append([r["categoria"], r["subtipo"], r["marca"], r["modelo"], r["numero_parte"], int(r["stock"]),
                   int(r["prestado"]), r["ubicaciones"], "Sí" if r["en_remate"] else "",
                   float(r["costo_aprox"]) if r["costo_aprox"] is not None else None, r["descripcion"]])
    for c in ws[1]:
        c.font = Font(name="Arial", bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="1E2A33")
    for fila in ws.iter_rows(min_row=2):
        for c in fila:
            c.font = Font(name="Arial")
            c.alignment = Alignment(vertical="top", wrap_text=(c.column == 11))
    for i, ancho in enumerate([26, 18, 16, 26, 16, 8, 9, 22, 10, 12, 60], start=1):
        ws.column_dimensions[get_column_letter(i)].width = ancho
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    nombre = f"inventario_{datetime.now(ZONA):%Y-%m-%d}.xlsx"
    return send_file(buf, as_attachment=True, download_name=nombre,
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


# ---------------------------------------------------------------- administración de usuarios
@app.route("/usuarios", methods=["GET", "POST"])
@requiere("admin")
def usuarios():
    if request.method == "POST":
        f = request.form
        usuario, clave = f.get("usuario", "").strip().lower(), f.get("clave", "")
        if not usuario or not f.get("nombre", "").strip():
            flash("Escribe el usuario y el nombre.", "error")
        elif f.get("rol") not in ROLES:
            flash("Rol no válido.", "error")
        elif len(clave) < 8:
            flash("La contraseña debe tener al menos 8 caracteres.", "error")
        else:
            try:
                ejecutar("INSERT INTO usuarios(usuario, nombre, clave_hash, rol) VALUES (%s, %s, %s, %s)",
                         (usuario, f["nombre"].strip(), generate_password_hash(clave), f["rol"]))
                db().commit()
                flash(f"Usuario «{usuario}» creado.", "ok")
            except pgerr.UniqueViolation:
                db().rollback()
                flash("Ya existe un usuario con ese nombre.", "error")
        return redirect(url_for("usuarios"))
    filas = consultar("SELECT * FROM usuarios ORDER BY activo DESC, usuario")
    return render_template("usuarios.html", filas=filas)


@app.post("/usuarios/<int:uid>")
@requiere("admin")
def usuario_editar(uid):
    f = request.form
    u = uno("SELECT * FROM usuarios WHERE id = %s", (uid,))
    if u is None:
        abort(404)
    rol, activo = f.get("rol", u["rol"]), 1 if f.get("activo") else 0
    if rol not in ROLES:
        abort(400)
    admins = escalar("SELECT COUNT(*) FROM usuarios WHERE rol = 'admin' AND activo = 1 AND id <> %s", (uid,))
    if admins == 0 and (rol != "admin" or not activo):
        flash("Debe quedar al menos un administrador activo.", "error")
        return redirect(url_for("usuarios"))
    ejecutar("UPDATE usuarios SET rol = %s, activo = %s, nombre = %s WHERE id = %s",
             (rol, activo, f.get("nombre", u["nombre"]).strip() or u["nombre"], uid))
    if f.get("clave"):
        if len(f["clave"]) < 8:
            flash("La contraseña nueva debe tener al menos 8 caracteres.", "error")
            db().rollback()
            return redirect(url_for("usuarios"))
        ejecutar("UPDATE usuarios SET clave_hash = %s WHERE id = %s", (generate_password_hash(f["clave"]), uid))
    db().commit()
    flash("Usuario actualizado.", "ok")
    return redirect(url_for("usuarios"))


# ---------------------------------------------------------------- línea de comandos y arranque
def crear_usuario_cli(args):
    import getpass
    if not args:
        sys.exit("Uso: python app.py crear-usuario NOMBRE [admin|editor|lector]")
    usuario = args[0].strip().lower()
    rol = args[1] if len(args) > 1 else "admin"
    if rol not in ROLES:
        sys.exit("El rol debe ser admin, editor o lector.")
    nombre = input("Nombre completo: ").strip() or usuario
    clave = getpass.getpass("Contraseña (mínimo 8 caracteres): ")
    if len(clave) < 8 or clave != getpass.getpass("Repite la contraseña: "):
        sys.exit("Las contraseñas no coinciden o son muy cortas.")
    with conectar() as con:
        try:
            con.execute("INSERT INTO usuarios(usuario, nombre, clave_hash, rol) VALUES (%s, %s, %s, %s)",
                        (usuario, nombre, generate_password_hash(clave), rol))
        except pgerr.UniqueViolation:
            sys.exit("Ya existe ese usuario.")
    print(f"Usuario '{usuario}' creado con rol {rol}.")


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "crear-usuario":
        crear_usuario_cli(sys.argv[2:])
    else:
        host = os.environ.get("INVENTARIO_HOST", "0.0.0.0")
        puerto = int(os.environ.get("INVENTARIO_PUERTO", "8000"))
        try:
            from waitress import serve
            print(f"Inventario en http://{host}:{puerto}  (Ctrl+C para detener)")
            serve(app, host=host, port=puerto, threads=8)
        except ImportError:
            print("waitress no está instalado; usando el servidor de desarrollo de Flask.")
            app.run(host=host, port=puerto)
