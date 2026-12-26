"""Escenarios de prueba de la API de servicio técnico.

Los usa probar.py (contra PostgreSQL real) y, en desarrollo, un ejecutor local sobre SQLite.
Cada ejecutor aporta:
    A               módulo app (Flask)
    ok(cond, msg)   registra un resultado
    sql(q, params)  valor escalar de una consulta directa a la base (nombres con esquema: servicio_tecnico.x / comun.x)
    usuario(usuario, nombre, rol, codigo)  crea un usuario (y su papel en servicio técnico si rol no es None); devuelve su id
"""
from datetime import datetime, timedelta, timezone

CLAVE = "clave12345"


def correr(A, ok, sql, usuario):
    def api(tok, metodo, ruta, cuerpo=None):
        c = A.app.test_client()
        h = {"Authorization": f"Bearer {tok}"} if tok else {}
        r = c.open("/api/v1" + ruta, method=metodo, json=cuerpo, headers=h)
        datos = r.get_json(silent=True) if r.mimetype == "application/json" else r.data
        return r.status_code, datos

    def entrar(u):
        s, d = api(None, "POST", "/login", {"usuario": u, "clave": CLAVE, "dispositivo": "prueba"})
        assert s == 200, f"login de {u}: {s} {d}"
        return d["token"]

    # ------------------------------------------------------------ usuarios de prueba
    uid = {
        "jefe": usuario("jefe1", "Jefa Rojas", "jefe", "J-01"),
        "t1": usuario("tec1", "Juan Pérez", "tecnico", "T-05"),
        "t2": usuario("tec2", "Luis Mora", "tecnico", "T-07"),
        "adm": usuario("admin1", "Ana Administración", "administracion", None),
        "ajeno": usuario("ajeno", "Sin Acceso", None, None),
    }
    # ------------------------------------------------------------ acceso
    s, _ = api(None, "POST", "/login", {"usuario": "jefe1", "clave": "mala"})
    ok(s == 401, "clave incorrecta se rechaza")
    s, _ = api(None, "POST", "/login", {"usuario": "ajeno", "clave": CLAVE})
    ok(s == 401, "un usuario sin papel en servicio técnico no puede entrar")
    ok(api(None, "GET", "/casos")[0] == 401, "sin token no se accede a los casos")
    ok(api("token-falso", "GET", "/casos")[0] == 401, "un token inventado se rechaza")
    jefe, t1, t2, adm = entrar("jefe1"), entrar("tec1"), entrar("tec2"), entrar("admin1")
    s, d = api(jefe, "GET", "/yo")
    ok(s == 200 and d["usuario"]["rol"] == "jefe" and d["usuario"]["codigo"] == "J-01", "GET /yo devuelve rol y código")
    ok(sql("SELECT COUNT(*) FROM servicio_tecnico.tokens WHERE token_hash = %s", (jefe,)) == 0,
       "el token no se guarda en claro (solo su huella)")

    # ------------------------------------------------------------ clientes
    s, d = api(jefe, "POST", "/clientes", {"razon_social": "Access Telecom S.A.C.", "ruc": "20522885925",
                                           "direccion": "Av. Simón Bolívar 524", "telefono": "998 156 980"})
    ok(s == 201, "el jefe crea un cliente")
    cli1 = d["cliente"]["id"]
    ok(api(jefe, "POST", "/clientes", {"razon_social": "Otro", "ruc": "123"})[0] == 400, "RUC de longitud incorrecta se rechaza")
    ok(api(jefe, "POST", "/clientes", {"razon_social": "Repetido", "ruc": "20522885925"})[0] == 409, "RUC repetido se rechaza")
    ok(api(jefe, "POST", "/clientes", {"razon_social": " "})[0] == 400, "cliente sin nombre se rechaza")
    ok(api(t1, "POST", "/clientes", {"razon_social": "No puede"})[0] == 403, "un técnico no crea clientes")
    s, d = api(adm, "POST", "/clientes", {"razon_social": "Colegio San Martín", "direccion": "Jr. Lima 100"})
    ok(s == 201, "administración crea clientes")
    cli2 = d["cliente"]["id"]
    s, d = api(t1, "GET", "/clientes?q=colegio+MARTIN")
    ok(s == 200 and [c["id"] for c in d["clientes"]] == [cli2], "búsqueda de clientes sin tildes ni mayúsculas")
    s, d = api(t1, "GET", "/clientes?q=20522885")
    ok(s == 200 and [c["id"] for c in d["clientes"]] == [cli1], "búsqueda de clientes por RUC")
    ok(api(jefe, "PATCH", f"/clientes/{cli2}", {"telefono": "555"})[0] == 200, "se edita un cliente")
    ok(api(jefe, "GET", f"/clientes/{cli2}")[1]["cliente"]["telefono"] == "555", "se consulta un cliente por id")

    # ------------------------------------------------------------ personal
    s, d = api(jefe, "GET", "/personal")
    ok(s == 200 and len(d["personal"]) >= 5, "el jefe lista al personal")
    ok(api(t1, "GET", "/personal")[0] == 403, "un técnico no ve la lista de personal")
    ok(api(jefe, "PUT", f"/personal/{uid['ajeno']}", {"rol": "tecnico", "codigo": "T-09"})[0] == 200, "el jefe da acceso a una persona")
    ok(api(jefe, "PUT", f"/personal/{uid['ajeno']}", {"rol": None})[0] == 200, "y se lo quita")
    ok(api(jefe, "PUT", f"/personal/{uid['jefe']}", {"rol": "tecnico"})[0] == 409, "el jefe no puede quitarse su propio rol")
    s, d = api(jefe, "GET", "/tecnicos")
    ok(s == 200 and {t["id"] for t in d["tecnicos"]} >= {uid["t1"], uid["t2"]}, "lista de técnicos asignables")

    # ------------------------------------------------------------ crear caso
    ok(api(t1, "POST", "/casos", {"cliente_id": cli1})[0] == 403, "un técnico no crea casos")
    ok(api(jefe, "POST", "/casos", {"cliente_id": 99999})[0] == 400, "no se crea un caso con un cliente inexistente")
    ok(api(jefe, "POST", "/casos", {"cliente_id": cli1, "tipo_atencion": "otro"})[0] == 400, "tipo de atención inválido")
    s, caso = api(jefe, "POST", "/casos", {
        "cliente_id": cli1, "tipo_atencion": "garantia", "acto": "recepcion", "lugar": "local_ms", "referencia_ot": "OT 3922",
        "falla_reportada": "No enciende", "equipos": [{"marca": "Crestron", "modelo": "DMPS3-4K-150-C", "serie": "14055806"}],
        "tecnicos": [uid["t1"]]})
    ok(s == 201 and caso["estado"] == "asignado", "caso creado con técnico queda 'asignado'")
    cid = caso["id"]
    ok(caso["numero_interno"] == f"{cid:06d}", "número interno de 6 dígitos")
    s, c0 = api(jefe, "POST", "/casos", {"cliente_id": cli2})
    ok(s == 201 and c0["estado"] == "abierto", "caso sin técnico queda 'abierto'")
    cid0 = c0["id"]

    # ------------------------------------------------------------ quién ve qué
    ids = lambda r: {x["id"] for x in r["casos"]}
    ok(cid in ids(api(t1, "GET", "/casos")[1]) and cid0 not in ids(api(t1, "GET", "/casos")[1]), "el técnico ve solo sus casos")
    ok(api(t2, "GET", "/casos")[1]["total"] == 0, "otro técnico no ve casos ajenos")
    ok(api(t2, "GET", f"/casos/{cid}")[0] == 404, "caso ajeno responde 404 al técnico")
    ok({cid, cid0} <= ids(api(jefe, "GET", "/casos")[1]), "el jefe ve todos los casos")
    ok({cid, cid0} <= ids(api(adm, "GET", "/casos")[1]), "administración ve todos los casos")
    ok(api(adm, "PATCH", f"/casos/{cid}", {"cambios": {"observaciones": {"base": "", "nuevo": "x"}}})[0] == 403,
       "administración no edita casos")
    s, d = api(t1, "GET", f"/casos/{cid}")
    ok(s == 200 and d["permisos"]["editar"] and "iniciar" in d["permisos"]["acciones"] and not d["permisos"]["gestionar"],
       "permisos del técnico asignado")

    # ------------------------------------------------------------ edición con conflictos
    def patch(tok, id_, **cambios):
        return api(tok, "PATCH", f"/casos/{id_}", {"cambios": {k: {"base": b, "nuevo": n} for k, (b, n) in cambios.items()}})

    s, d = patch(t1, cid, falla_reportada=("No enciende", "No enciende; zumbido leve"), atencion=("", "Ing. Ramos"))
    ok(s == 200 and set(d["aplicados"]) == {"falla_reportada", "atencion"} and not d["conflictos"], "el técnico edita varios campos")
    s, d = patch(t1, cid, falla_reportada=("No enciende", "No enciende; zumbido leve"))
    ok(s == 200 and d["aplicados"] == ["falla_reportada"] and not d["conflictos"], "reintentar el mismo cambio no genera conflicto")
    s, d = patch(jefe, cid, falla_reportada=("No enciende", "Otro texto del jefe"), observaciones=("", "Urgente"))
    ok(s == 200 and "falla_reportada" in d["conflictos"] and d["aplicados"] == ["observaciones"], "conflicto solo en el campo en disputa")
    ok(d["conflictos"]["falla_reportada"]["actual"] == "No enciende; zumbido leve", "el conflicto trae el valor actual")
    ok(d["caso"]["campos"]["falla_reportada"] == "No enciende; zumbido leve", "lo del otro no se pisa")
    s, d = patch(jefe, cid, falla_reportada=("No enciende; zumbido leve", "Otro texto del jefe"))
    ok(s == 200 and d["aplicados"] == ["falla_reportada"], "resolver el conflicto con la base nueva se aplica")
    s, d = patch(t1, cid, fecha=("2026-01-01", "2026-02-02"))
    ok(s == 403, "el técnico no cambia la fecha")
    fecha_actual = api(jefe, "GET", f"/casos/{cid}")[1]["campos"]["fecha"]
    s, d = patch(jefe, cid, fecha=(fecha_actual, "2026-03-04"))
    ok(s == 200 and not d["conflictos"] and d["caso"]["campos"]["fecha"] == "2026-03-04", "el jefe cambia la fecha")
    ok(patch(t1, cid, tipo_atencion=("garantia", "inventado"))[0] == 400, "valor de lista inválido")
    ok(patch(t1, cid, observaciones=("Urgente", "x" * 5000))[0] == 400, "texto demasiado largo")
    ok(patch(t1, cid, no_existe=("", "x"))[0] == 400, "campo desconocido")
    ok(api(t1, "PATCH", f"/casos/{cid}", {"cambios": {"observaciones": {"nuevo": "x"}}})[0] == 400, "falta 'base' en un cambio")
    antes = api(jefe, "GET", f"/casos/{cid}")[1]["campos"]
    s, _ = patch(t1, cid, accesorios=("", "Cable"), tipo_atencion=("garantia", "inventado"))
    ok(s == 400 and api(jefe, "GET", f"/casos/{cid}")[1]["campos"] == antes, "si un cambio es inválido no se guarda ninguno")
    nuevos = [{"marca": "Crestron", "modelo": "DMPS3-4K-150-C", "serie": "14055806"}, {"marca": "Extron", "modelo": "DA2", "serie": "A-77"}, {"marca": "", "modelo": "", "serie": ""}]
    base_eq = api(t1, "GET", f"/casos/{cid}")[1]["campos"]["equipos"]
    s, d = patch(t1, cid, equipos=(base_eq, nuevos))
    ok(s == 200 and len(d["caso"]["campos"]["equipos"]) == 2, "se guardan los equipos (filas vacías se descartan)")
    s, d = patch(jefe, cid, equipos=(base_eq, [{"marca": "X", "modelo": "Y", "serie": "Z"}]))
    ok(s == 200 and "equipos" in d["conflictos"], "conflicto al cambiar la lista de equipos desde una base vieja")
    s, d = patch(jefe, cid, cliente_id=(cli1, cli2))
    ok(s == 200 and d["caso"]["cliente"]["id"] == cli2, "el jefe cambia el cliente")
    ok(patch(t1, cid, cliente_id=(cli2, cli1))[0] == 403, "el técnico no cambia el cliente")
    api(jefe, "PATCH", f"/casos/{cid}", {"cambios": {"cliente_id": {"base": cli2, "nuevo": cli1}}})

    # ------------------------------------------------------------ flujo de trabajo
    hace30 = (datetime.now(timezone.utc) - timedelta(minutes=30)).isoformat()
    ok(api(t2, "POST", f"/casos/{cid}/iniciar", {})[0] == 404, "quien no está asignado no puede iniciar")
    s, d = api(t1, "POST", f"/casos/{cid}/iniciar", {"ocurrio_en": hace30})
    mio = next(t for t in d["tecnicos"] if t["usuario_id"] == uid["t1"])
    dif = abs((datetime.fromisoformat(mio["hora_inicio"]).astimezone(timezone.utc) - datetime.fromisoformat(hace30)).total_seconds())
    ok(s == 200 and d["estado"] == "en_atencion" and dif < 5, "iniciar usa la hora del teléfono y pasa a 'en atención'")
    s, d = api(t1, "POST", f"/casos/{cid}/iniciar", {"ocurrio_en": "2099-01-01T00:00:00Z"})
    mio2 = next(t for t in d["tecnicos"] if t["usuario_id"] == uid["t1"])
    ok(s == 200 and mio2["hora_inicio"] == mio["hora_inicio"], "iniciar dos veces no cambia la hora")
    ok(api(t1, "POST", f"/casos/{cid}/terminar")[0] == 422, "no se termina sin descripción del trabajo")
    patch(t1, cid, descripcion_trabajo=("", "Se cambió el fusible interno"))
    s, d = api(t1, "POST", f"/casos/{cid}/salida", {})
    ok(s == 200 and next(t for t in d["tecnicos"] if t["usuario_id"] == uid["t1"])["hora_salida"], "se marca la salida")
    s, d = api(t1, "POST", f"/casos/{cid}/terminar")
    ok(s == 200 and d["estado"] == "terminado", "el técnico termina el caso")
    ok(patch(t1, cid, observaciones=("Urgente", "Urgente. Cliente avisado"))[0] == 200, "un caso terminado aún se puede completar")
    ok(api(t1, "POST", f"/casos/{cid}/reabrir", {"motivo": "x"})[0] == 403, "el técnico no reabre")
    ok(api(jefe, "POST", f"/casos/{cid}/reabrir", {})[0] == 422, "reabrir exige motivo")
    s, d = api(jefe, "POST", f"/casos/{cid}/reabrir", {"motivo": "Falta un repuesto"})
    ok(s == 200 and d["estado"] == "en_atencion", "el jefe reabre con motivo")
    s, h = api(t1, "GET", f"/casos/{cid}/historial")
    acciones = [x["accion"] for x in h["historial"]]
    ok(s == 200 and {"creado", "campo", "estado", "inicio", "salida", "tecnico_asignado"} <= set(acciones), "el historial registra todo")
    ok(all(x["usuario"] for x in h["historial"]), "cada entrada del historial dice quién fue")
    ok(api(t2, "GET", f"/casos/{cid}/historial")[0] == 404, "el historial de un caso ajeno no se ve")

    # ------------------------------------------------------------ reasignar técnicos
    s, d = api(jefe, "PUT", f"/casos/{cid}/tecnicos", {"tecnicos": [uid["t2"]]})
    ok(s == 200 and [t["nombre"] for t in d["tecnicos"] if not t["retirado"]] == ["Luis Mora"], "el jefe reasigna al caso")
    ok(any(t["retirado"] and t["hora_inicio"] for t in d["tecnicos"]), "quien salió conserva sus horas en el registro")
    ok(api(t1, "GET", f"/casos/{cid}")[0] == 404 and api(t2, "GET", f"/casos/{cid}")[0] == 200, "al reasignar cambia quién ve el caso")
    ok(api(t2, "PUT", f"/casos/{cid}/tecnicos", {"tecnicos": []})[0] == 403, "un técnico no reasigna")
    ok(api(jefe, "PUT", f"/casos/{cid}/tecnicos", {"tecnicos": [uid["ajeno"]]})[0] == 400, "no se asigna a quien no es del personal")
    s, d = api(jefe, "PUT", f"/casos/{cid0}/tecnicos", {"tecnicos": [uid["t1"], uid["t2"]]})
    ok(s == 200 and d["estado"] == "asignado", "asignar a un caso abierto lo pasa a 'asignado'")
    s, d = api(jefe, "PUT", f"/casos/{cid0}/tecnicos", {"tecnicos": []})
    ok(s == 200 and d["estado"] == "abierto", "quitar a todos lo devuelve a 'abierto'")

    # ------------------------------------------------------------ búsquedas
    ok(cid in ids(api(jefe, "GET", "/casos?q=14055806")[1]), "buscar por serie")
    ok(cid in ids(api(jefe, "GET", "/casos?q=access+TELECOM")[1]), "buscar por cliente (sin tildes ni mayúsculas)")
    ok(cid in ids(api(jefe, "GET", f"/casos?q={cid}")[1]), "buscar por número de caso")
    ok(cid in ids(api(jefe, "GET", "/casos?estado=en_atencion")[1]) and cid not in ids(api(jefe, "GET", "/casos?estado=anulado")[1]), "filtrar por estado")
    ok(cid0 not in ids(api(jefe, "GET", "/casos?mios=1")[1]), "filtrar 'solo los míos'")
    s, d = api(t2, "GET", "/equipos/buscar?serie=a-77")
    ok(s == 200 and [r["caso_id"] for r in d["resultados"]] == [cid], "historial por número de serie (técnico asignado)")
    ok(api(t1, "GET", "/equipos/buscar?serie=a-77")[1]["resultados"] == [], "el técnico no ve series de casos ajenos")
    ok(api(jefe, "GET", "/equipos/buscar?serie=a")[0] == 400, "la búsqueda por serie pide 3 caracteres")

    # ------------------------------------------------------------ PDF
    s, pdf = api(jefe, "GET", f"/casos/{cid}/pdf")
    ok(s == 200 and pdf[:4] == b"%PDF", "el jefe genera el PDF")
    try:
        import io
        import pypdf
        texto = "".join(p.extract_text() for p in pypdf.PdfReader(io.BytesIO(pdf)).pages)
        ok("Access Telecom" in texto and f"{cid:06d}" in texto and "Luis Mora" in texto, "el PDF contiene cliente, número y técnico")
        ok(len(pypdf.PdfReader(io.BytesIO(pdf)).pages) == 2, "copia CLIENTE y copia EMPRESA")
    except ImportError:
        pass
    ok(api(t1, "GET", f"/casos/{cid}/pdf")[0] == 404, "no se genera el PDF de un caso ajeno")
    ok(api(jefe, "GET", f"/casos/{cid}/pdf?copia=otra")[0] == 400, "copia inválida")

    # ------------------------------------------------------------ anular y bloqueo
    ok(api(jefe, "POST", f"/casos/{cid}/anular", {})[0] == 422, "anular exige motivo")
    s, d = api(jefe, "POST", f"/casos/{cid}/anular", {"motivo": "Duplicado"})
    ok(s == 200 and d["estado"] == "anulado" and d["anulado_motivo"] == "Duplicado", "el jefe anula con motivo")
    ok(patch(jefe, cid, observaciones=("Urgente. Cliente avisado", "x"))[0] == 403, "un caso anulado no se edita")
    ok(api(jefe, "POST", f"/casos/{cid}/anular", {"motivo": "otra vez"})[0] == 409, "no se anula dos veces")
    ok(api(jefe, "PUT", f"/casos/{cid}/tecnicos", {"tecnicos": []})[0] == 409, "no se reasigna un caso anulado")
    ok(api(jefe, "GET", f"/casos/{cid}/pdf")[0] == 200, "un caso anulado aún genera PDF (con marca de agua)")

    # ------------------------------------------------------------ cerrar sesión
    ok(api(t1, "POST", "/logout")[0] == 200 and api(t1, "GET", "/yo")[0] == 401, "cerrar sesión invalida el token")
    sql("UPDATE servicio_tecnico.personal SET activo = 0 WHERE usuario_id = %s", (uid["t2"],))
    ok(api(t2, "GET", "/yo")[0] == 401, "desactivar a una persona corta su acceso al instante")
    return uid
