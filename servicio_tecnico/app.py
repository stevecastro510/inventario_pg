#!/usr/bin/env python3
"""Servicio técnico: API + PWA para casos con técnicos asignados.

    python app.py                                   -> inicia el servidor (puerto 8001)
    python app.py agregar-personal USUARIO ROL [CÓDIGO]
        ROL: jefe, tecnico o administracion. El usuario ya debe existir en el inventario (comun.usuarios).

La app móvil (PWA) está en static/. Toda la lógica vive en la API (/api/v1) para que luego
pueda usarla también una app nativa o una pantalla web de escritorio.
"""
import hashlib
import os
import secrets
import sys
import time
import unicodedata
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from functools import wraps
from zoneinfo import ZoneInfo

import psycopg
from flask import Flask, Response, g, jsonify, request, send_from_directory
from psycopg import errors as pgerr
from psycopg.rows import dict_row
from werkzeug.security import check_password_hash

BASE = os.path.dirname(os.path.abspath(__file__))
STATIC = os.path.join(BASE, "static")
ZONA = ZoneInfo(os.environ.get("INVENTARIO_TZ", "America/Lima"))
# Conexión: variables estándar de libpq (PGHOST, PGDATABASE, PGUSER, PGPASSWORD).

ESTADOS = ("abierto", "asignado", "en_atencion", "terminado", "firmado", "anulado")
EDITABLES = {"abierto", "asignado", "en_atencion", "terminado"}   # firmado y anulado quedan bloqueados
TIPOS = ("servicio", "alquiler", "contrato", "garantia", "demo", "prestamo")
ACTOS = ("recepcion", "entrega")
LUGARES = ("local_ms", "on_site")
ROLES_PERSONAL = ("jefe", "tecnico", "administracion")
CAMPOS_TEXTO = {"atencion": 200, "referencia_ot": 60, "accesorios": 2000, "falla_reportada": 4000,
                "descripcion_trabajo": 6000, "observaciones": 4000}
CAMPOS_VALIDOS = set(CAMPOS_TEXTO) | {"tipo_atencion", "acto", "lugar", "fecha", "cliente_id", "equipos"}
SOLO_JEFE = {"cliente_id", "fecha"}
POR_PAGINA = 30
DIAS_TOKEN = 30

app = Flask(__name__, static_folder=STATIC, static_url_path="/static")
app.config["MAX_CONTENT_LENGTH"] = 2 * 1024 * 1024


# ---------------------------------------------------------------- utilidades
class ApiError(Exception):
    def __init__(self, mensaje, codigo=400):
        super().__init__(mensaje)
        self.mensaje, self.codigo = mensaje, codigo


@app.errorhandler(ApiError)
def _api_error(e):
    return jsonify({"error": e.mensaje}), e.codigo


@app.errorhandler(404)
def _no_encontrado(_):
    return jsonify({"error": "No encontrado."}), 404


@app.errorhandler(405)
def _metodo(_):
    return jsonify({"error": "Método no permitido."}), 405


@app.errorhandler(413)
def _grande(_):
    return jsonify({"error": "La solicitud es demasiado grande."}), 413


@app.after_request
def _cabeceras(resp):
    if request.path.startswith("/api/"):
        resp.headers["Cache-Control"] = "no-store"
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    return resp


def ahora():
    return datetime.now(timezone.utc)


def iso(v):
    if v is None:
        return None
    if isinstance(v, datetime):
        return v.astimezone(ZONA).isoformat(timespec="seconds")
    return str(v)


def normalizar(texto):
    texto = unicodedata.normalize("NFD", str(texto or "").lower())
    return "".join(c for c in texto if unicodedata.category(c) != "Mn")


def _esc(texto):
    return texto.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _json():
    d = request.get_json(silent=True)
    return d if isinstance(d, dict) else {}


def numero_interno(cid):
    return f"{int(cid):06d}"


# ---------------------------------------------------------------- base de datos
def conectar():
    return psycopg.connect("", row_factory=dict_row, options="-c search_path=servicio_tecnico,comun")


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
    with db().cursor() as cur:
        cur.execute(sql, params or None)
        return cur.fetchall()


def uno(sql, params=None):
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
    """Todo se guarda o nada. Un ApiError dentro del bloque deshace los cambios y se propaga."""
    con = db()
    try:
        yield con
        con.commit()
    except Exception:
        con.rollback()
        raise


# ---------------------------------------------------------------- acceso (token por dispositivo)
_intentos = {}


def cargar_usuario():
    h = request.headers.get("Authorization", "")
    if not h.startswith("Bearer "):
        raise ApiError("Falta iniciar sesión.", 401)
    huella = hashlib.sha256(h[7:].strip().encode()).hexdigest()
    fila = uno("""SELECT t.id AS token_id, u.id, u.usuario, u.nombre, p.rol, p.codigo
                  FROM tokens t JOIN usuarios u ON u.id = t.usuario_id JOIN personal p ON p.usuario_id = u.id
                  WHERE t.token_hash = %s AND t.revocado_en IS NULL AND t.expira > %s
                    AND u.activo = 1 AND p.activo = 1""", (huella, ahora()))
    if fila is None:
        raise ApiError("Sesión no válida o vencida.", 401)
    g.user = fila


def requiere(*roles):
    def deco(fn):
        @wraps(fn)
        def interior(*a, **k):
            cargar_usuario()
            if roles and g.user["rol"] not in roles:
                raise ApiError("No tienes permiso para hacer esto.", 403)
            return fn(*a, **k)
        return interior
    return deco


def _datos_usuario(u):
    return {"id": u["id"], "usuario": u["usuario"], "nombre": u["nombre"], "rol": u["rol"], "codigo": u["codigo"]}


@app.post("/api/v1/login")
def login():
    ip = request.remote_addr
    n, desde = _intentos.get(ip, (0, time.time()))
    if time.time() - desde > 600:
        n, desde = 0, time.time()
    if n >= 8:
        raise ApiError("Demasiados intentos fallidos. Espera unos minutos.", 429)
    d = _json()
    u = uno("""SELECT u.id, u.usuario, u.nombre, u.clave_hash, p.rol, p.codigo
               FROM usuarios u JOIN personal p ON p.usuario_id = u.id
               WHERE u.usuario = %s AND u.activo = 1 AND p.activo = 1""", (str(d.get("usuario", "")).strip().lower(),))
    if u is None or not check_password_hash(u["clave_hash"], str(d.get("clave", ""))):
        _intentos[ip] = (n + 1, desde)
        raise ApiError("Usuario o contraseña incorrectos.", 401)
    _intentos.pop(ip, None)
    token = secrets.token_urlsafe(32)
    t = ahora()
    ejecutar("INSERT INTO tokens(token_hash, usuario_id, dispositivo, creado, expira) VALUES (%s, %s, %s, %s, %s)",
             (hashlib.sha256(token.encode()).hexdigest(), u["id"], str(d.get("dispositivo", ""))[:120] or None,
              t, t + timedelta(days=DIAS_TOKEN)))
    db().commit()
    return {"token": token, "usuario": _datos_usuario(u)}


@app.post("/api/v1/logout")
@requiere()
def logout():
    ejecutar("UPDATE tokens SET revocado_en = %s WHERE id = %s", (ahora(), g.user["token_id"]))
    db().commit()
    return {"ok": True}


@app.get("/api/v1/yo")
@requiere()
def yo():
    return {"usuario": _datos_usuario(g.user)}


# ---------------------------------------------------------------- personal
@app.get("/api/v1/personal")
@requiere("jefe")
def personal_lista():
    filas = consultar("""SELECT u.id, u.usuario, u.nombre, u.activo AS usuario_activo, p.rol, p.codigo, p.activo AS personal_activo
                         FROM usuarios u LEFT JOIN personal p ON p.usuario_id = u.id ORDER BY lower(u.nombre)""")
    return {"personal": [dict(f) for f in filas]}


@app.put("/api/v1/personal/<int:uid>")
@requiere("jefe")
def personal_guardar(uid):
    d = _json()
    rol = d.get("rol") or None
    if rol is not None and rol not in ROLES_PERSONAL:
        raise ApiError("Rol no válido.")
    codigo = str(d.get("codigo") or "").strip()[:20] or None
    if uid == g.user["id"] and rol != "jefe":
        raise ApiError("No puedes quitarte el rol de jefe de servicio a ti mismo.", 409)
    if escalar("SELECT 1 FROM usuarios WHERE id = %s", (uid,)) is None:
        raise ApiError("Usuario no encontrado.", 404)
    activo = 1 if rol else 0
    if escalar("SELECT 1 FROM personal WHERE usuario_id = %s", (uid,)):
        ejecutar("UPDATE personal SET rol = COALESCE(%s, rol), codigo = %s, activo = %s WHERE usuario_id = %s",
                 (rol, codigo, activo, uid))
    elif rol:
        ejecutar("INSERT INTO personal(usuario_id, rol, codigo, activo) VALUES (%s, %s, %s, 1)", (uid, rol, codigo))
    db().commit()
    return {"ok": True}


@app.get("/api/v1/tecnicos")
@requiere("jefe", "administracion")
def tecnicos_lista():
    filas = consultar("""SELECT p.usuario_id AS id, u.nombre, p.codigo, p.rol FROM personal p
                         JOIN usuarios u ON u.id = p.usuario_id
                         WHERE p.activo = 1 AND u.activo = 1 AND p.rol IN ('tecnico', 'jefe')
                         ORDER BY lower(u.nombre)""")
    return {"tecnicos": [dict(f) for f in filas]}


# ---------------------------------------------------------------- clientes
def _leer_cliente(d, parcial=False):
    out = {}
    razon = " ".join(str(d.get("razon_social", "")).split())
    if "razon_social" in d or not parcial:
        if not razon:
            raise ApiError("Escribe el nombre o razón social del cliente.")
        out["razon_social"] = razon[:200]
    if "ruc" in d or not parcial:
        ruc = str(d.get("ruc") or "").strip()
        if ruc and not (ruc.isdigit() and len(ruc) == 11):
            raise ApiError("El RUC debe tener 11 dígitos.")
        out["ruc"] = ruc or None
    for campo, largo in (("direccion", 250), ("telefono", 60)):
        if campo in d or not parcial:
            out[campo] = str(d.get(campo) or "").strip()[:largo] or None
    return out


@app.get("/api/v1/clientes")
@requiere()
def clientes_lista():
    donde, params = [], []
    for palabra in normalizar(request.args.get("q", "")).split():
        donde.append("norm(COALESCE(razon_social, '') || ' ' || COALESCE(ruc, '')) LIKE %s")
        params.append(f"%{_esc(palabra)}%")
    sql = "SELECT id, razon_social, ruc, direccion, telefono FROM clientes"
    if donde:
        sql += " WHERE " + " AND ".join(donde)
    filas = consultar(sql + " ORDER BY lower(razon_social) LIMIT 50", params)
    return {"clientes": [dict(f) for f in filas]}


@app.get("/api/v1/clientes/<int:cid>")
@requiere()
def clientes_ver(cid):
    c = uno("SELECT id, razon_social, ruc, direccion, telefono FROM clientes WHERE id = %s", (cid,))
    if c is None:
        raise ApiError("Cliente no encontrado.", 404)
    return {"cliente": dict(c)}


@app.post("/api/v1/clientes")
@requiere("jefe", "administracion")
def clientes_crear():
    c = _leer_cliente(_json())
    t = ahora()
    try:
        fila = uno("""INSERT INTO clientes(razon_social, ruc, direccion, telefono, creado, actualizado)
                      VALUES (%s, %s, %s, %s, %s, %s) RETURNING id""",
                   (c["razon_social"], c["ruc"], c["direccion"], c["telefono"], t, t))
        db().commit()
    except pgerr.UniqueViolation:
        db().rollback()
        raise ApiError("Ya existe un cliente con ese RUC.", 409)
    return {"cliente": {"id": fila["id"], **c}}, 201


@app.patch("/api/v1/clientes/<int:cid>")
@requiere("jefe", "administracion")
def clientes_editar(cid):
    c = _leer_cliente(_json(), parcial=True)
    if not c:
        raise ApiError("No hay cambios.")
    if escalar("SELECT 1 FROM clientes WHERE id = %s", (cid,)) is None:
        raise ApiError("Cliente no encontrado.", 404)
    sets = ", ".join(f"{k} = %s" for k in c) + ", actualizado = %s"
    try:
        ejecutar(f"UPDATE clientes SET {sets} WHERE id = %s", list(c.values()) + [ahora(), cid])
        db().commit()
    except pgerr.UniqueViolation:
        db().rollback()
        raise ApiError("Ya existe un cliente con ese RUC.", 409)
    return {"cliente": dict(uno("SELECT id, razon_social, ruc, direccion, telefono FROM clientes WHERE id = %s", (cid,)))}


# ---------------------------------------------------------------- normalización de campos de un caso
def _txt(v):
    return (v if isinstance(v, str) else ("" if v is None else str(v))).strip()


def _equipos_norm(v, validar):
    if not isinstance(v, list):
        if validar:
            raise ApiError("Los equipos deben ser una lista.")
        return []
    if validar and len(v) > 30:
        raise ApiError("Máximo 30 equipos por caso.")
    salida = []
    for e in v:
        if not isinstance(e, dict):
            if validar:
                raise ApiError("Equipo no válido.")
            continue
        fila = {k: _txt(e.get(k)) for k in ("marca", "modelo", "serie")}
        if validar and any(len(x) > 120 for x in fila.values()):
            raise ApiError("Marca, modelo y serie admiten hasta 120 caracteres.")
        if any(fila.values()):
            salida.append(fila)
    return salida


def normalizar_valor(campo, v, validar=True):
    if campo in CAMPOS_TEXTO:
        t = _txt(v)
        if validar and len(t) > CAMPOS_TEXTO[campo]:
            raise ApiError(f"El campo «{campo}» admite hasta {CAMPOS_TEXTO[campo]} caracteres.")
        return t
    if campo == "tipo_atencion":
        if validar and v not in TIPOS:
            raise ApiError("Tipo de atención no válido.")
        return v
    if campo in ("acto", "lugar"):
        v = v or None
        if validar and v is not None and v not in (ACTOS if campo == "acto" else LUGARES):
            raise ApiError(f"Valor no válido para «{campo}».")
        return v
    if campo == "fecha":
        try:
            return date.fromisoformat(str(v)[:10]).isoformat()
        except ValueError:
            if validar:
                raise ApiError("Fecha no válida (use AAAA-MM-DD).")
            return str(v)
    if campo == "cliente_id":
        try:
            n = int(v)
        except (TypeError, ValueError):
            if validar:
                raise ApiError("Cliente no válido.")
            return v
        if validar and escalar("SELECT 1 FROM clientes WHERE id = %s", (n,)) is None:
            raise ApiError("El cliente no existe.")
        return n
    if campo == "equipos":
        return _equipos_norm(v, validar)
    raise ApiError(f"Campo desconocido: {campo}")


def _resumen_equipos(lista):
    return "; ".join(" ".join(x for x in (e["marca"], e["modelo"]) if x) + (f" (serie {e['serie']})" if e["serie"] else "")
                     for e in lista)


def valores_actuales(c, cid):
    v = {k: _txt(c[k]) for k in CAMPOS_TEXTO}
    v["tipo_atencion"] = c["tipo_atencion"]
    v["acto"] = c["acto"] or None
    v["lugar"] = c["lugar"] or None
    v["fecha"] = str(c["fecha"])[:10]
    v["cliente_id"] = c["cliente_id"]
    v["equipos"] = [{"marca": _txt(e["marca"]), "modelo": _txt(e["modelo"]), "serie": _txt(e["serie"])}
                    for e in consultar("SELECT marca, modelo, serie FROM caso_equipos WHERE caso_id = %s ORDER BY orden, id", (cid,))]
    return v


# ---------------------------------------------------------------- permisos, historial y detalle
def log(cid, accion, campo=None, anterior=None, nuevo=None):
    ejecutar("""INSERT INTO historial(caso_id, usuario_id, fecha, accion, campo, anterior, nuevo)
                VALUES (%s, %s, %s, %s, %s, %s, %s)""", (cid, g.user["id"], ahora(), accion, campo, anterior, nuevo))


def mi_asignacion(cid):
    return uno("SELECT * FROM asignaciones WHERE caso_id = %s AND tecnico_id = %s AND retirado_en IS NULL",
               (cid, g.user["id"]))


def permisos(c):
    rol, es_jefe = g.user["rol"], g.user["rol"] == "jefe"
    mi = mi_asignacion(c["id"])
    ver = es_jefe or rol == "administracion" or mi is not None
    estado = c["estado"]
    acciones = []
    if ver:
        if mi and estado in ("asignado", "en_atencion"):
            if mi["hora_inicio"] is None:
                acciones.append("iniciar")
            elif mi["hora_salida"] is None:
                acciones.append("salida")
        elif mi and estado == "terminado" and mi["hora_inicio"] is not None and mi["hora_salida"] is None:
            acciones.append("salida")
        if (es_jefe or mi) and estado in ("asignado", "en_atencion"):
            acciones.append("terminar")
        if es_jefe and estado == "terminado":
            acciones.append("reabrir")
        if es_jefe and estado not in ("anulado", "firmado"):
            acciones.append("anular")
    return {"ver": ver, "editar": ver and estado in EDITABLES and (es_jefe or mi is not None),
            "gestionar": es_jefe and estado != "anulado", "acciones": acciones, "_asignacion": mi}


def detalle(cid):
    c = uno("""SELECT c.*, cl.razon_social, cl.ruc, cl.direccion, cl.telefono, u.nombre AS creado_por_nombre
               FROM casos c JOIN clientes cl ON cl.id = c.cliente_id LEFT JOIN usuarios u ON u.id = c.creado_por
               WHERE c.id = %s""", (cid,))
    if c is None:
        raise ApiError("Caso no encontrado.", 404)
    perm = permisos(c)
    if not perm["ver"]:
        raise ApiError("Caso no encontrado.", 404)
    perm.pop("_asignacion")
    tecnicos = consultar("""SELECT a.tecnico_id AS usuario_id, u.nombre, p.codigo, a.hora_inicio, a.hora_salida, a.retirado_en
                            FROM asignaciones a JOIN usuarios u ON u.id = a.tecnico_id
                            LEFT JOIN personal p ON p.usuario_id = a.tecnico_id
                            WHERE a.caso_id = %s ORDER BY a.id""", (cid,))
    return {
        "id": c["id"], "numero_interno": numero_interno(c["id"]), "estado": c["estado"],
        "cliente": {"id": c["cliente_id"], "razon_social": c["razon_social"], "ruc": c["ruc"],
                    "direccion": c["direccion"], "telefono": c["telefono"]},
        "campos": valores_actuales(c, cid),
        "tecnicos": [{"usuario_id": t["usuario_id"], "nombre": t["nombre"], "codigo": t["codigo"],
                      "hora_inicio": iso(t["hora_inicio"]), "hora_salida": iso(t["hora_salida"]),
                      "retirado": t["retirado_en"] is not None} for t in tecnicos],
        "permisos": perm, "anulado_motivo": c["anulado_motivo"], "creado_por": c["creado_por_nombre"],
        "creado": iso(c["creado"]), "actualizado": iso(c["actualizado"]),
    }


def caso_para_escribir(cid):
    """Bloquea el caso y comprueba que quien llama puede verlo (si no, responde como si no existiera)."""
    c = uno("SELECT * FROM casos WHERE id = %s FOR UPDATE", (cid,))
    if c is None:
        raise ApiError("Caso no encontrado.", 404)
    perm = permisos(c)
    if not perm["ver"]:
        raise ApiError("Caso no encontrado.", 404)
    return c, perm


def tocar(cid):
    ejecutar("UPDATE casos SET actualizado = %s WHERE id = %s", (ahora(), cid))


def cambiar_estado(cid, anterior, nuevo, motivo=None):
    ejecutar("UPDATE casos SET estado = %s WHERE id = %s", (nuevo, cid))
    log(cid, "estado", "estado", anterior, nuevo if not motivo else f"{nuevo} — {motivo}")


# ---------------------------------------------------------------- lista de casos
def _filtro_visibilidad(donde, params):
    if g.user["rol"] == "tecnico" or request.args.get("mios"):
        donde.append("EXISTS (SELECT 1 FROM asignaciones a WHERE a.caso_id = c.id AND a.tecnico_id = %s AND a.retirado_en IS NULL)")
        params.append(g.user["id"])


@app.get("/api/v1/casos")
@requiere()
def casos_lista():
    donde, params = [], []
    _filtro_visibilidad(donde, params)
    estados = [e for e in request.args.get("estado", "").split(",") if e in ESTADOS]
    if estados:
        donde.append("c.estado IN (" + ", ".join(["%s"] * len(estados)) + ")")
        params += estados
    for palabra in normalizar(request.args.get("q", "")).split():
        like = f"%{_esc(palabra)}%"
        donde.append("""(norm(COALESCE(cl.razon_social, '') || ' ' || COALESCE(c.referencia_ot, '') || ' ' ||
                              COALESCE(c.falla_reportada, '') || ' ' || COALESCE(c.atencion, '')) LIKE %s
                        OR EXISTS (SELECT 1 FROM caso_equipos e WHERE e.caso_id = c.id AND
                                   norm(COALESCE(e.marca, '') || ' ' || COALESCE(e.modelo, '') || ' ' || COALESCE(e.serie, '')) LIKE %s)
                        OR CAST(c.id AS TEXT) = %s)""")
        params += [like, like, palabra.lstrip("0") or "0"]
    cuerpo = " FROM casos c JOIN clientes cl ON cl.id = c.cliente_id" + (" WHERE " + " AND ".join(donde) if donde else "")
    total = escalar("SELECT COUNT(*)" + cuerpo, params)
    pagina = int(request.args["pagina"]) if request.args.get("pagina", "").isdigit() and int(request.args["pagina"]) > 0 else 1
    filas = consultar("SELECT c.id, c.estado, c.tipo_atencion, c.fecha, c.referencia_ot, c.actualizado, cl.razon_social AS cliente"
                      + cuerpo + " ORDER BY c.actualizado DESC, c.id DESC LIMIT %s OFFSET %s",
                      params + [POR_PAGINA, (pagina - 1) * POR_PAGINA])
    ids = [f["id"] for f in filas]
    tecnicos, equipos = {}, {}
    if ids:
        marcas = ", ".join(["%s"] * len(ids))
        for t in consultar(f"""SELECT a.caso_id, u.nombre FROM asignaciones a JOIN usuarios u ON u.id = a.tecnico_id
                               WHERE a.retirado_en IS NULL AND a.caso_id IN ({marcas}) ORDER BY a.id""", ids):
            tecnicos.setdefault(t["caso_id"], []).append(t["nombre"])
        for e in consultar(f"SELECT caso_id, marca, modelo, serie FROM caso_equipos WHERE caso_id IN ({marcas}) ORDER BY orden, id", ids):
            equipos.setdefault(e["caso_id"], []).append(e)
    casos = []
    for f in filas:
        eq = equipos.get(f["id"], [])
        casos.append({"id": f["id"], "numero_interno": numero_interno(f["id"]), "estado": f["estado"],
                      "tipo_atencion": f["tipo_atencion"], "cliente": f["cliente"], "fecha": str(f["fecha"])[:10],
                      "referencia_ot": f["referencia_ot"], "tecnicos": tecnicos.get(f["id"], []),
                      "equipos": _resumen_equipos([{k: _txt(e[k]) for k in ("marca", "modelo", "serie")} for e in eq[:2]])
                      + (f" (+{len(eq) - 2} más)" if len(eq) > 2 else ""),
                      "actualizado": iso(f["actualizado"])})
    return {"casos": casos, "total": total, "pagina": pagina, "por_pagina": POR_PAGINA}


@app.get("/api/v1/equipos/buscar")
@requiere()
def equipos_buscar():
    serie = normalizar(request.args.get("serie", "")).strip()
    if len(serie) < 3:
        raise ApiError("Escribe al menos 3 caracteres de la serie.")
    donde, params = ["norm(COALESCE(e.serie, '')) LIKE %s"], [f"%{_esc(serie)}%"]
    _filtro_visibilidad(donde, params)
    filas = consultar("""SELECT c.id, c.estado, c.fecha, cl.razon_social AS cliente, e.marca, e.modelo, e.serie
                         FROM caso_equipos e JOIN casos c ON c.id = e.caso_id JOIN clientes cl ON cl.id = c.cliente_id
                         WHERE """ + " AND ".join(donde) + " ORDER BY c.fecha DESC, c.id DESC LIMIT 50", params)
    return {"resultados": [{"caso_id": f["id"], "numero_interno": numero_interno(f["id"]), "estado": f["estado"],
                            "fecha": str(f["fecha"])[:10], "cliente": f["cliente"], "marca": f["marca"],
                            "modelo": f["modelo"], "serie": f["serie"]} for f in filas]}


# ---------------------------------------------------------------- crear y ver casos
def _validar_tecnicos(ids):
    if not isinstance(ids, list):
        raise ApiError("La lista de técnicos no es válida.")
    try:
        ids = sorted({int(i) for i in ids})
    except (TypeError, ValueError):
        raise ApiError("La lista de técnicos no es válida.")
    if not ids:
        return []
    filas = consultar("""SELECT p.usuario_id AS id, u.nombre FROM personal p JOIN usuarios u ON u.id = p.usuario_id
                         WHERE p.activo = 1 AND u.activo = 1 AND p.rol IN ('tecnico', 'jefe') AND p.usuario_id IN ("""
                      + ", ".join(["%s"] * len(ids)) + ")", ids)
    if len(filas) != len(ids):
        raise ApiError("Alguno de los técnicos elegidos no está disponible.")
    return filas


def fijar_tecnicos(cid, estado, filas):
    """Deja asignados exactamente a 'filas' (lista de {id, nombre}); ajusta el estado si hace falta."""
    nuevos = {f["id"]: f["nombre"] for f in filas}
    actuales = {a["tecnico_id"]: a for a in consultar("SELECT * FROM asignaciones WHERE caso_id = %s", (cid,))}
    t = ahora()
    for tid, a in actuales.items():
        if a["retirado_en"] is None and tid not in nuevos:
            ejecutar("UPDATE asignaciones SET retirado_en = %s WHERE id = %s", (t, a["id"]))
            log(cid, "tecnico_retirado", nuevo=escalar("SELECT nombre FROM usuarios WHERE id = %s", (tid,)))
    for tid, nombre in nuevos.items():
        a = actuales.get(tid)
        if a is None:
            ejecutar("INSERT INTO asignaciones(caso_id, tecnico_id, asignado_por, asignado_en) VALUES (%s, %s, %s, %s)",
                     (cid, tid, g.user["id"], t))
            log(cid, "tecnico_asignado", nuevo=nombre)
        elif a["retirado_en"] is not None:
            ejecutar("UPDATE asignaciones SET retirado_en = NULL, asignado_por = %s, asignado_en = %s WHERE id = %s",
                     (g.user["id"], t, a["id"]))
            log(cid, "tecnico_asignado", nuevo=nombre)
    if estado == "abierto" and nuevos:
        cambiar_estado(cid, "abierto", "asignado")
    elif estado == "asignado" and not nuevos:
        cambiar_estado(cid, "asignado", "abierto")


@app.post("/api/v1/casos")
@requiere("jefe")
def caso_crear():
    d = _json()
    cliente_id = normalizar_valor("cliente_id", d.get("cliente_id"))
    valores = {"tipo_atencion": normalizar_valor("tipo_atencion", d.get("tipo_atencion") or "servicio"),
               "acto": normalizar_valor("acto", d.get("acto")), "lugar": normalizar_valor("lugar", d.get("lugar")),
               "fecha": normalizar_valor("fecha", d.get("fecha") or datetime.now(ZONA).date().isoformat())}
    for campo in CAMPOS_TEXTO:
        valores[campo] = normalizar_valor(campo, d.get(campo)) or None
    equipos = normalizar_valor("equipos", d.get("equipos") or [])
    tecnicos = _validar_tecnicos(d.get("tecnicos") or [])
    t = ahora()
    with transaccion():
        cid = uno("""INSERT INTO casos(cliente_id, atencion, referencia_ot, tipo_atencion, acto, lugar, fecha, accesorios,
                                       falla_reportada, descripcion_trabajo, observaciones, estado, creado_por, creado, actualizado)
                     VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'abierto', %s, %s, %s) RETURNING id""",
                  (cliente_id, valores["atencion"], valores["referencia_ot"], valores["tipo_atencion"], valores["acto"],
                   valores["lugar"], valores["fecha"], valores["accesorios"], valores["falla_reportada"],
                   valores["descripcion_trabajo"], valores["observaciones"], g.user["id"], t, t))["id"]
        for i, e in enumerate(equipos):
            ejecutar("INSERT INTO caso_equipos(caso_id, orden, marca, modelo, serie) VALUES (%s, %s, %s, %s, %s)",
                     (cid, i, e["marca"] or None, e["modelo"] or None, e["serie"] or None))
        log(cid, "creado")
        fijar_tecnicos(cid, "abierto", tecnicos)
    return detalle(cid), 201


@app.get("/api/v1/casos/<int:cid>")
@requiere()
def caso_ver(cid):
    return detalle(cid)


@app.get("/api/v1/casos/<int:cid>/historial")
@requiere()
def caso_historial(cid):
    detalle(cid)   # comprueba que existe y que puede verlo
    filas = consultar("""SELECT h.fecha, u.nombre AS usuario, h.accion, h.campo, h.anterior, h.nuevo
                         FROM historial h LEFT JOIN usuarios u ON u.id = h.usuario_id
                         WHERE h.caso_id = %s ORDER BY h.id DESC LIMIT 200""", (cid,))
    return {"historial": [{"fecha": iso(f["fecha"]), "usuario": f["usuario"], "accion": f["accion"], "campo": f["campo"],
                           "anterior": f["anterior"], "nuevo": f["nuevo"]} for f in filas]}


# ---------------------------------------------------------------- editar (con aviso de conflictos)
def aplicar_campo(cid, campo, anterior, nuevo):
    if campo == "equipos":
        ejecutar("DELETE FROM caso_equipos WHERE caso_id = %s", (cid,))
        for i, e in enumerate(nuevo):
            ejecutar("INSERT INTO caso_equipos(caso_id, orden, marca, modelo, serie) VALUES (%s, %s, %s, %s, %s)",
                     (cid, i, e["marca"] or None, e["modelo"] or None, e["serie"] or None))
        log(cid, "campo", "equipos", _resumen_equipos(anterior) or None, _resumen_equipos(nuevo) or None)
        return
    valor = None if nuevo == "" else nuevo
    ejecutar(f"UPDATE casos SET {campo} = %s WHERE id = %s", (valor, cid))   # 'campo' viene de una lista fija
    if campo == "cliente_id":
        nombre = lambda i: escalar("SELECT razon_social FROM clientes WHERE id = %s", (i,))
        log(cid, "campo", "cliente", nombre(anterior), nombre(nuevo))
    else:
        log(cid, "campo", campo, anterior or None, valor)


@app.patch("/api/v1/casos/<int:cid>")
@requiere()
def caso_editar(cid):
    cambios = _json().get("cambios")
    if not isinstance(cambios, dict) or not cambios:
        raise ApiError("No hay cambios que guardar.")
    aplicados, conflictos = [], {}
    with transaccion():
        c, perm = caso_para_escribir(cid)
        if not perm["editar"]:
            raise ApiError("Este caso ya no se puede editar.", 403)
        actuales = valores_actuales(c, cid)
        hubo = False
        for campo, cambio in cambios.items():
            if campo not in CAMPOS_VALIDOS:
                raise ApiError(f"Campo desconocido: {campo}")
            if campo in SOLO_JEFE and g.user["rol"] != "jefe":
                raise ApiError("Solo el jefe de servicio puede cambiar este dato.", 403)
            if not isinstance(cambio, dict) or "nuevo" not in cambio or "base" not in cambio:
                raise ApiError(f"El cambio de «{campo}» debe incluir 'base' y 'nuevo'.")
            nuevo = normalizar_valor(campo, cambio["nuevo"])
            base = normalizar_valor(campo, cambio["base"], validar=False)
            actual = actuales[campo]
            if actual == nuevo:                     # ya estaba así (p. ej. un reintento tras perder la señal)
                aplicados.append(campo)
            elif actual != base:                    # otra persona lo cambió antes: no se pisa en silencio
                conflictos[campo] = {"actual": actual}
            else:
                aplicar_campo(cid, campo, actual, nuevo)
                aplicados.append(campo)
                hubo = True
        if hubo:
            tocar(cid)
    return {"aplicados": aplicados, "conflictos": conflictos, "caso": detalle(cid)}


@app.put("/api/v1/casos/<int:cid>/tecnicos")
@requiere("jefe")
def caso_tecnicos(cid):
    filas = _validar_tecnicos(_json().get("tecnicos") or [])
    with transaccion():
        c, _ = caso_para_escribir(cid)
        if c["estado"] in ("anulado", "firmado"):
            raise ApiError("Este caso ya no admite cambios de técnicos.", 409)
        fijar_tecnicos(cid, c["estado"], filas)
        tocar(cid)
    return detalle(cid)


# ---------------------------------------------------------------- acciones del flujo
def momento():
    """Hora en que ocurrió la acción en el teléfono (puede llegar tarde si no había señal)."""
    ahora_ = ahora()
    d = _json().get("ocurrio_en")
    if d:
        try:
            t = datetime.fromisoformat(str(d).replace("Z", "+00:00"))
            if t.tzinfo is None:
                t = t.replace(tzinfo=ZONA)
            t = t.astimezone(timezone.utc)
            if ahora_ - timedelta(days=7) <= t <= ahora_ + timedelta(minutes=5):
                return t
        except ValueError:
            pass
    return ahora_


@app.post("/api/v1/casos/<int:cid>/iniciar")
@requiere()
def caso_iniciar(cid):
    t = momento()
    with transaccion():
        c, perm = caso_para_escribir(cid)
        mi = perm["_asignacion"]
        if mi is None:
            raise ApiError("No estás asignado a este caso.", 403)
        if c["estado"] not in ("asignado", "en_atencion"):
            raise ApiError("El caso no está en un estado que permita iniciar la atención.", 409)
        if mi["hora_inicio"] is None:
            ejecutar("UPDATE asignaciones SET hora_inicio = %s WHERE id = %s", (t, mi["id"]))
            log(cid, "inicio", nuevo=iso(t))
        if c["estado"] == "asignado":
            cambiar_estado(cid, "asignado", "en_atencion")
        tocar(cid)
    return detalle(cid)


@app.post("/api/v1/casos/<int:cid>/salida")
@requiere()
def caso_salida(cid):
    t = momento()
    with transaccion():
        c, perm = caso_para_escribir(cid)
        mi = perm["_asignacion"]
        if mi is None:
            raise ApiError("No estás asignado a este caso.", 403)
        if c["estado"] not in ("en_atencion", "terminado"):
            raise ApiError("El caso no está en un estado que permita marcar la salida.", 409)
        if mi["hora_inicio"] is None:
            raise ApiError("Primero inicia la atención.", 409)
        if mi["hora_salida"] is None:
            ejecutar("UPDATE asignaciones SET hora_salida = %s WHERE id = %s", (t, mi["id"]))
            log(cid, "salida", nuevo=iso(t))
            tocar(cid)
    return detalle(cid)


@app.post("/api/v1/casos/<int:cid>/terminar")
@requiere()
def caso_terminar(cid):
    with transaccion():
        c, perm = caso_para_escribir(cid)
        if g.user["rol"] != "jefe" and perm["_asignacion"] is None:
            raise ApiError("No estás asignado a este caso.", 403)
        if c["estado"] not in ("asignado", "en_atencion"):
            raise ApiError("El caso no está en un estado que permita terminarlo.", 409)
        if not _txt(c["descripcion_trabajo"]) or not escalar("SELECT 1 FROM caso_equipos WHERE caso_id = %s", (cid,)):
            raise ApiError("Para terminar agrega al menos un equipo y la descripción del trabajo.", 422)
        cambiar_estado(cid, c["estado"], "terminado")
        tocar(cid)
    return detalle(cid)


def _motivo():
    m = _txt(_json().get("motivo"))
    if not m:
        raise ApiError("Escribe el motivo.", 422)
    return m[:500]


@app.post("/api/v1/casos/<int:cid>/reabrir")
@requiere("jefe")
def caso_reabrir(cid):
    motivo = _motivo()
    with transaccion():
        c, _ = caso_para_escribir(cid)
        if c["estado"] != "terminado":
            raise ApiError("Solo se puede reabrir un caso terminado.", 409)
        cambiar_estado(cid, "terminado", "en_atencion", motivo)
        tocar(cid)
    return detalle(cid)


@app.post("/api/v1/casos/<int:cid>/anular")
@requiere("jefe")
def caso_anular(cid):
    motivo = _motivo()
    with transaccion():
        c, _ = caso_para_escribir(cid)
        if c["estado"] in ("anulado", "firmado"):
            raise ApiError("Este caso ya no se puede anular.", 409)
        ejecutar("UPDATE casos SET anulado_motivo = %s WHERE id = %s", (motivo, cid))
        cambiar_estado(cid, c["estado"], "anulado", motivo)
        tocar(cid)
    return detalle(cid)


# ---------------------------------------------------------------- PDF
@app.get("/api/v1/casos/<int:cid>/pdf")
@requiere()
def caso_pdf(cid):
    from pdf import generar_pdf
    caso = detalle(cid)
    copia = request.args.get("copia", "ambas")
    if copia not in ("cliente", "empresa", "ambas"):
        raise ApiError("Copia no válida.")
    datos = generar_pdf(caso, copia, ZONA)
    return Response(datos, mimetype="application/pdf",
                    headers={"Content-Disposition": f'inline; filename="caso-{caso["numero_interno"]}.pdf"'})


# ---------------------------------------------------------------- PWA y arranque
@app.get("/")
def indice():
    return send_from_directory(STATIC, "index.html", max_age=0)


@app.get("/sw.js")
def service_worker():
    resp = send_from_directory(STATIC, "sw.js", mimetype="application/javascript", max_age=0)
    resp.headers["Cache-Control"] = "no-cache"
    return resp


@app.get("/manifest.webmanifest")
def manifiesto():
    return send_from_directory(STATIC, "manifest.webmanifest", mimetype="application/manifest+json", max_age=3600)


@app.get("/salud")
def salud():
    return {"ok": True}


def agregar_personal_cli(args):
    if len(args) < 2 or args[1] not in ROLES_PERSONAL:
        sys.exit("Uso: python app.py agregar-personal USUARIO jefe|tecnico|administracion [CÓDIGO]")
    usuario, rol = args[0].strip().lower(), args[1]
    codigo = args[2] if len(args) > 2 else None
    with conectar() as con:
        u = con.execute("SELECT id FROM usuarios WHERE usuario = %s", (usuario,)).fetchone()
        if u is None:
            sys.exit(f"No existe el usuario '{usuario}'. Créalo primero en el inventario (pantalla Usuarios).")
        if con.execute("SELECT 1 FROM personal WHERE usuario_id = %s", (u["id"],)).fetchone():
            con.execute("UPDATE personal SET rol = %s, codigo = %s, activo = 1 WHERE usuario_id = %s", (rol, codigo, u["id"]))
        else:
            con.execute("INSERT INTO personal(usuario_id, rol, codigo, activo) VALUES (%s, %s, %s, 1)", (u["id"], rol, codigo))
    print(f"'{usuario}' queda como {rol}" + (f" con código {codigo}." if codigo else "."))


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "agregar-personal":
        agregar_personal_cli(sys.argv[2:])
    else:
        host = os.environ.get("SERVICIO_HOST", "0.0.0.0")
        puerto = int(os.environ.get("SERVICIO_PUERTO", "8001"))
        try:
            from waitress import serve
            print(f"Servicio técnico en http://{host}:{puerto}  (Ctrl+C para detener)")
            serve(app, host=host, port=puerto, threads=8)
        except ImportError:
            app.run(host=host, port=puerto)
