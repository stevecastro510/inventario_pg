"""PDF del reporte de servicio técnico, con el formato de la ficha en papel (A4 vertical).

generar_pdf(caso, copia, zona) -> bytes
  caso:  el diccionario que devuelve la API (GET /api/v1/casos/<id>)
  copia: 'cliente', 'empresa' o 'ambas' (una hoja por copia, con su etiqueta al pie)
Los datos de la empresa y las condiciones se leen de empresa.json (editable sin tocar el código).
"""
import io
import json
import os
from datetime import datetime

from reportlab.graphics import renderPDF
from reportlab.graphics.barcode.qr import QrCodeWidget
from reportlab.graphics.shapes import Drawing
from reportlab.lib.colors import Color, HexColor, black
from reportlab.lib.pagesizes import A4
from reportlab.lib.utils import ImageReader, simpleSplit
from reportlab.pdfgen import canvas

BASE = os.path.dirname(os.path.abspath(__file__))
LOGO = os.path.join(BASE, "static", "logo.png")
AZUL = HexColor("#1B2A6B")
ROJO = HexColor("#C0151B")
GRIS = HexColor("#8A8F98")
ANCHO, ALTO = A4
IZQ, DER = 28, ANCHO - 28

TIPOS = [("servicio", "Servicio"), ("alquiler", "Alquiler"), ("contrato", "Contrato"),
         ("garantia", "Garantía"), ("demo", "Demo"), ("prestamo", "Préstamo")]
ACTOS = [("recepcion", "Recepción"), ("entrega", "Entrega")]
LUGARES = [("local_ms", "Local MS"), ("on_site", "On-Site")]
ESTADOS = {"abierto": "Abierto", "asignado": "Asignado", "en_atencion": "En atención", "terminado": "Terminado",
           "firmado": "Firmado", "anulado": "ANULADO"}

FILAS_EQUIPOS_MAX = 5      # más equipos van a la hoja de anexo
LINEA = 11                 # alto de línea de los textos


def _empresa():
    por_defecto = {"nombre": "MULTIMEDIA SOLUTIONS S.A.C.", "ruc": "", "direccion": "", "telefonos": "", "correo": "",
                   "web": "", "servicios": "", "condiciones": []}
    try:
        with open(os.path.join(BASE, "empresa.json"), encoding="utf-8") as f:
            por_defecto.update(json.load(f))
    except (OSError, ValueError):
        pass
    return por_defecto


def _fecha(s):
    try:
        y, m, d = str(s)[:10].split("-")
        return f"{d}/{m}/{y}"
    except ValueError:
        return str(s or "")


def _hora(s, zona):
    if not s:
        return None
    try:
        t = datetime.fromisoformat(str(s))
        if t.tzinfo is not None:
            t = t.astimezone(zona)
        return t
    except ValueError:
        return None


def _t(c, x, y, texto, fuente="Helvetica", tam=9, color=black, alinear="izq"):
    c.setFont(fuente, tam)
    c.setFillColor(color)
    {"izq": c.drawString, "der": c.drawRightString, "centro": c.drawCentredString}[alinear](x, y, str(texto or ""))


def _casilla(c, x, y, marcada, etiqueta):
    c.setStrokeColor(AZUL)
    c.setLineWidth(0.8)
    c.rect(x, y - 1, 8, 8)
    if marcada:
        c.setLineWidth(1.4)
        c.line(x + 1.5, y + 0.5, x + 6.5, y + 5.5)
        c.line(x + 1.5, y + 5.5, x + 6.5, y + 0.5)
    _t(c, x + 12, y, etiqueta, "Helvetica-Bold", 8.5, AZUL)


def _linea_punteada(c, x1, x2, y):
    c.setStrokeColor(GRIS)
    c.setLineWidth(0.4)
    c.setDash(2, 2)
    c.line(x1, y, x2, y)
    c.setDash()


def _caja(c, x, y_arriba, ancho, alto, radio=6):
    c.setStrokeColor(AZUL)
    c.setLineWidth(1.1)
    c.roundRect(x, y_arriba - alto, ancho, alto, radio)


def _texto_en_caja(c, texto, x, y_arriba, ancho, lineas_max):
    """Escribe 'texto' ajustado al ancho; devuelve True si se cortó por falta de espacio."""
    lineas = simpleSplit(str(texto or ""), "Helvetica", 8.5, ancho)
    cortado = len(lineas) > lineas_max
    for i, ln in enumerate(lineas[:lineas_max]):
        if cortado and i == lineas_max - 1:
            ln = (ln[:-14] if len(ln) > 14 else ln) + " … (sigue en anexo)"
        _t(c, x, y_arriba - i * LINEA, ln, "Helvetica", 8.5)
    return cortado


def _hoja(c, caso, copia, zona, emp):
    campos, cliente = caso["campos"], caso["cliente"]
    anexo = []   # (titulo, contenido) de lo que no cupo en la hoja

    # ------------------------------------------------------------ encabezado
    if os.path.exists(LOGO):
        c.drawImage(ImageReader(LOGO), IZQ, ALTO - 28 - 70, width=103, height=70, mask="auto")
    else:
        _t(c, IZQ, ALTO - 50, emp["nombre"], "Helvetica-Bold", 12, AZUL)
    x_emp = 150
    _t(c, x_emp, ALTO - 36, emp["nombre"], "Helvetica-Bold", 9.5)
    lineas_emp = simpleSplit(emp["direccion"], "Helvetica", 7.8, 180) + [emp["telefonos"], emp["correo"], emp["web"]]
    if emp.get("ruc"):
        lineas_emp.append(f"R.U.C. {emp['ruc']}")
    for i, ln in enumerate(lineas_emp[:8]):
        _t(c, x_emp, ALTO - 48 - i * 9.5, ln, "Helvetica", 7.8)

    _caja(c, 392, ALTO - 24, DER - 392, 74, 8)
    _t(c, (392 + DER) / 2, ALTO - 45, "REPORTE DE SERVICIO", "Helvetica-Bold", 11.5, AZUL, "centro")
    _t(c, (392 + DER) / 2, ALTO - 58, "TECNICO", "Helvetica-Bold", 11.5, AZUL, "centro")
    _t(c, (392 + DER) / 2, ALTO - 78, f"Caso interno N° {caso['numero_interno']}", "Helvetica-Bold", 11, ROJO, "centro")

    qr = QrCodeWidget(f"MSCASO-{caso['numero_interno']}")
    x0, y0, x1, y1 = qr.getBounds()
    lado = 46
    d = Drawing(lado, lado, transform=[lado / (x1 - x0), 0, 0, lado / (y1 - y0), 0, 0])
    d.add(qr)
    renderPDF.draw(d, c, 338, ALTO - 26 - lado)
    _t(c, 361, ALTO - 26 - lado - 8, f"MSCASO-{caso['numero_interno']}", "Helvetica", 5.5, GRIS, "centro")

    # párrafo de servicios
    y = ALTO - 112
    for i, ln in enumerate(simpleSplit(emp.get("servicios", ""), "Helvetica", 7.4, DER - IZQ)[:3]):
        _t(c, IZQ, y - i * 9, ln, "Helvetica", 7.4, AZUL)

    # ------------------------------------------------------------ cliente
    y_top = ALTO - 142
    _caja(c, IZQ, y_top, DER - IZQ, 62, 9)
    filas = [("Cliente:", cliente["razon_social"], "R.U.C.:", cliente["ruc"]),
             ("Dirección:", cliente["direccion"], "Teléfono:", cliente["telefono"]),
             ("Atención:", campos["atencion"], "Ref./O.T. N°:", campos["referencia_ot"])]
    for i, (e1, v1, e2, v2) in enumerate(filas):
        yy = y_top - 17 - i * 18
        _t(c, IZQ + 8, yy, e1, "Helvetica-Bold", 9, AZUL)
        _linea_punteada(c, IZQ + 62, 385, yy - 2)
        texto = str(v1 or "")
        while texto and c.stringWidth(texto, "Helvetica", 8.5) > 315:
            texto = texto[:-1]
        _t(c, IZQ + 64, yy, texto, "Helvetica", 8.5)
        _t(c, 395, yy, e2, "Helvetica-Bold", 9, AZUL)
        _linea_punteada(c, 395 + c.stringWidth(e2, "Helvetica-Bold", 9) + 4, DER - 8, yy - 2)
        _t(c, 399 + c.stringWidth(e2, "Helvetica-Bold", 9), yy, str(v2 or "")[:34], "Helvetica", 8.5)

    # ------------------------------------------------------------ fecha, horas y tipo de atención
    y_top = ALTO - 210
    _caja(c, IZQ, y_top, DER - IZQ, 36, 6)
    inicios = [t for t in (_hora(x["hora_inicio"], zona) for x in caso["tecnicos"] if not x["retirado"]) if t]
    salidas = [t for t in (_hora(x["hora_salida"], zona) for x in caso["tecnicos"] if not x["retirado"]) if t]
    _t(c, IZQ + 8, y_top - 13, "Fecha", "Helvetica-Bold", 8.5, AZUL)
    _t(c, IZQ + 8, y_top - 27, _fecha(campos["fecha"]), "Helvetica", 8.5)
    _t(c, IZQ + 66, y_top - 13, "H.Inicio", "Helvetica-Bold", 8.5, AZUL)
    _t(c, IZQ + 66, y_top - 27, min(inicios).strftime("%H:%M") if inicios else "", "Helvetica", 8.5)
    _t(c, IZQ + 118, y_top - 13, "H.Salida", "Helvetica-Bold", 8.5, AZUL)
    _t(c, IZQ + 118, y_top - 27, max(salidas).strftime("%H:%M") if salidas else "", "Helvetica", 8.5)
    c.setStrokeColor(AZUL)
    c.line(IZQ + 172, y_top, IZQ + 172, y_top - 36)
    for i, (clave, nombre) in enumerate(TIPOS):
        _casilla(c, IZQ + 182 + (i % 3) * 78, y_top - 14 - (i // 3) * 15, campos["tipo_atencion"] == clave, nombre)
    c.line(IZQ + 405, y_top, IZQ + 405, y_top - 36)
    for i, (clave, nombre) in enumerate(ACTOS):
        _casilla(c, IZQ + 413, y_top - 14 - i * 15, campos["acto"] == clave, nombre)
    for i, (clave, nombre) in enumerate(LUGARES):
        _casilla(c, IZQ + 476, y_top - 14 - i * 15, campos["lugar"] == clave, nombre)

    # ------------------------------------------------------------ equipos
    equipos = campos["equipos"]
    n = max(4, min(FILAS_EQUIPOS_MAX, len(equipos)))
    alto_eq = 20 + 15 * n
    y_top = ALTO - 252
    _caja(c, IZQ, y_top, DER - IZQ, alto_eq, 9)
    cols = [IZQ, IZQ + 195, IZQ + 380, DER]
    c.setStrokeColor(AZUL)
    for x in cols[1:3]:
        c.line(x, y_top, x, y_top - alto_eq)
    for i, titulo in enumerate(("Marca", "Modelo", "Serie N°")):
        _t(c, (cols[i] + cols[i + 1]) / 2, y_top - 13, titulo, "Helvetica-Bold", 9.5, AZUL, "centro")
    for i in range(n):
        yy = y_top - 33 - i * 15
        _linea_punteada(c, IZQ + 6, cols[1] - 6, yy - 2)
        _linea_punteada(c, cols[1] + 6, cols[2] - 6, yy - 2)
        _linea_punteada(c, cols[2] + 6, DER - 6, yy - 2)
        if i < len(equipos):
            for j, clave in enumerate(("marca", "modelo", "serie")):
                _t(c, cols[j] + 8, yy, str(equipos[i][clave] or "")[:34], "Helvetica", 8.5)
    if len(equipos) > n:
        anexo.append(("Equipos", [f"{i + 1}. " + " | ".join(x for x in (e['marca'], e['modelo'], e['serie']) if x)
                                  for i, e in enumerate(equipos)]))
        _t(c, DER - 8, y_top - alto_eq - 6.5, f"+ {len(equipos) - n} equipo(s) más: ver anexo", "Helvetica-Oblique", 7, ROJO, "der")

    # ------------------------------------------------------------ cuadros de texto
    y_cursor = y_top - alto_eq - 8
    extra = (5 - n) * 15
    for etiqueta, clave, alto in (("Accesorios:", "accesorios", 46), ("Falla reportada:", "falla_reportada", 56),
                                  ("Descripción del Trabajo:", "descripcion_trabajo", 124 + extra),
                                  ("Observaciones:", "observaciones", 56)):
        _caja(c, IZQ, y_cursor, DER - IZQ, alto, 6)
        _t(c, IZQ + 8, y_cursor - 14, etiqueta, "Helvetica-Bold", 9.5, AZUL)
        espacio = int((alto - 22) // LINEA)
        for i in range(espacio):
            _linea_punteada(c, IZQ + 8, DER - 8, y_cursor - 28 - i * LINEA - 2)
        if _texto_en_caja(c, campos[clave], IZQ + 10, y_cursor - 28, DER - IZQ - 20, espacio):
            anexo.append((etiqueta.rstrip(":"), campos[clave]))
        y_cursor -= alto + 4

    # ------------------------------------------------------------ condiciones
    y = y_cursor - 6
    _t(c, IZQ, y, "IMPORTANTE:", "Helvetica-Bold", 8.5, AZUL)
    y -= 10
    for i, cond in enumerate(emp.get("condiciones", []), 1):
        lineas = simpleSplit(f"{i}.- {cond}", "Helvetica", 6.8, DER - IZQ)
        for ln in lineas:
            _t(c, IZQ, y, ln, "Helvetica", 6.8)
            y -= 8
    # ------------------------------------------------------------ firmas
    yf = 74
    for x1, x2, texto in ((IZQ, 185, "V°B° Cliente"), (195, 290, "Aclaración de Firma"), (300, 368, "DNI N°")):
        _linea_punteada(c, x1, x2, yf + 14)
        _t(c, (x1 + x2) / 2, yf, texto, "Helvetica-Bold", 8.5, AZUL, "centro")
    c.setStrokeColor(AZUL)
    c.line(378, yf + 40, 378, yf - 6)
    activos = [t for t in caso["tecnicos"] if not t["retirado"]]
    for i, t in enumerate(activos[:2]):
        _t(c, 386, yf + 28 - i * 10, f"{t['nombre']}" + (f"  ({t['codigo']})" if t["codigo"] else ""), "Helvetica", 7.8)
    _linea_punteada(c, 386, DER, yf + 14)
    _t(c, 386, yf, "Multimedia Solutions", "Helvetica-Bold", 8.5, AZUL)
    _t(c, DER, yf, "Código", "Helvetica-Bold", 8.5, AZUL, "der")

    _t(c, DER, 30, "CLIENTE" if copia == "cliente" else "EMPRESA", "Helvetica-Bold", 11, ROJO, "der")
    _t(c, IZQ, 30, f"Estado del caso: {ESTADOS.get(caso['estado'], caso['estado'])}", "Helvetica", 7.2, GRIS)

    if caso["estado"] == "anulado":
        c.saveState()
        c.setFillColor(Color(0.75, 0.08, 0.1, alpha=0.18))
        c.setFont("Helvetica-Bold", 96)
        c.translate(ANCHO / 2, ALTO / 2)
        c.rotate(38)
        c.drawCentredString(0, 0, "ANULADO")
        c.restoreState()
    return anexo


def _pagina_anexo(c, caso, copia, anexo):
    c.showPage()
    _t(c, IZQ, ALTO - 40, f"ANEXO — Caso interno N° {caso['numero_interno']}  ({'copia cliente' if copia == 'cliente' else 'copia empresa'})",
       "Helvetica-Bold", 11, AZUL)
    y = ALTO - 66
    for titulo, contenido in anexo:
        _t(c, IZQ, y, titulo, "Helvetica-Bold", 10, AZUL)
        y -= 14
        lineas = contenido if isinstance(contenido, list) else simpleSplit(str(contenido or ""), "Helvetica", 9, DER - IZQ)
        for ln in lineas:
            if y < 50:
                c.showPage()
                y = ALTO - 50
            _t(c, IZQ, y, ln, "Helvetica", 9)
            y -= 12
        y -= 10


def generar_pdf(caso, copia, zona):
    emp = _empresa()
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    c.setTitle(f"Reporte de servicio técnico {caso['numero_interno']}")
    c.setAuthor(emp["nombre"])
    copias = ["cliente", "empresa"] if copia == "ambas" else [copia]
    for i, cp in enumerate(copias):
        if i:
            c.showPage()
        anexo = _hoja(c, caso, cp, zona, emp)
        if anexo:
            _pagina_anexo(c, caso, cp, anexo)
    c.save()
    return buf.getvalue()
