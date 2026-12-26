import re, sys, time
from playwright.sync_api import sync_playwright, expect

BASE = "http://127.0.0.1:8801"
fallos = []
def ok(c, m):
    print(("OK    " if c else "FALLA ") + m)
    if not c: fallos.append(m)

def sin_desborde(page, donde):
    d = page.evaluate("() => [document.documentElement.scrollWidth, innerWidth]")
    ok(d[0] <= d[1] + 1, f"sin desborde horizontal en {donde} ({d[0]} de {d[1]})")

def login(page, u):
    page.goto(BASE + "/")
    page.wait_for_selector("#f-login")
    page.fill("#u", u); page.fill("#c", "clave12345")
    page.click("#f-login button[type=submit]")
    page.wait_for_selector("#casos")

with sync_playwright() as p:
    b = p.chromium.launch()
    movil = p.devices["Pixel 5"]
    cj = b.new_context(**movil, locale="es-PE"); jefe = cj.new_page()
    ct = b.new_context(**movil, locale="es-PE", accept_downloads=True); tec = ct.new_page()
    for pg, nombre in ((jefe, "jefe"), (tec, "tec")):
        pg.on("pageerror", lambda e, n=nombre: (print("ERROR JS", n, e), fallos.append(f"error JS {n}: {e}")))
        pg.on("dialog", lambda d: d.accept("Motivo de prueba") if d.type == "prompt" else d.accept())

    # --- jefe: acceso, cliente y caso nuevo
    login(jefe, "jefe1")
    ok(jefe.locator("text=Casos").first.is_visible(), "el jefe entra y ve la lista")
    jefe.screenshot(path="/tmp/pwa_lista_vacia.png")
    jefe.goto(BASE + "/#/cliente/nuevo"); jefe.wait_for_selector("#f-cli")
    jefe.fill("#c-razon", "Colegio San Martín"); jefe.fill("#c-ruc", "20100100101"); jefe.fill("#c-tel", "555 1234")
    jefe.click("#f-cli button[type=submit]"); jefe.wait_for_timeout(500)
    jefe.goto(BASE + "/#/nuevo"); jefe.wait_for_selector("#bc")
    jefe.fill("#bc", "martin"); jefe.wait_for_selector("[data-cli]"); jefe.click("[data-cli]")
    ok("Colegio San Martín" in jefe.inner_text("#elegido"), "se elige el cliente creado desde la pantalla")
    jefe.fill("#n-ot", "OT 4001"); jefe.fill("#n-falla", "El proyector se apaga solo")
    jefe.wait_for_selector("#n-tecnicos input")
    jefe.locator("#n-tecnicos label", has_text="Juan Pérez").locator("input").check()
    jefe.click("#crear"); jefe.wait_for_selector("#f-falla")
    ok(jefe.locator(".chip.e-asignado").first.is_visible(), "el caso nuevo queda 'Asignado'")
    url_caso = jefe.url
    ok(jefe.input_value("#f-ot") == "OT 4001", "se guardó la referencia")
    sin_desborde(jefe, "el caso (jefe)")
    jefe.screenshot(path="/tmp/pwa_caso_jefe.png", full_page=True)

    # --- técnico: ve su caso, inicia y trabaja
    login(tec, "tec1")
    tec.wait_for_selector("a.caso")
    ok(tec.locator("a.caso").count() == 1 and "Colegio San Martín" in tec.inner_text("a.caso"), "el técnico ve solo su caso")
    ok(tec.locator("text=Nuevo caso").count() == 0, "el técnico no ve 'Nuevo caso'")
    sin_desborde(tec, "la lista")
    tec.screenshot(path="/tmp/pwa_lista_tec.png")
    tec.click("a.caso"); tec.wait_for_selector("#f-falla")
    tec.click("[data-accion=iniciar]"); tec.wait_for_selector(".chip.e-en_atencion")
    ok(tec.locator("[data-accion=salida]").is_visible(), "tras iniciar aparece 'Marcar salida'")
    tec.fill("#f-trabajo", "Se limpió el filtro y se reemplazó el ventilador"); tec.locator("#f-trabajo").blur()
    tec.click("#agregar-equipo")
    fila = tec.locator("#equipos .equipo").last
    fila.locator("[data-eq=marca]").fill("Epson"); fila.locator("[data-eq=modelo]").fill("EB-L200SW")
    fila.locator("[data-eq=serie]").fill("X4Y12345"); fila.locator("[data-eq=serie]").blur()
    tec.wait_for_function("() => document.querySelector('#banner').hidden")
    ok(True, "los cambios se envían solos (el aviso de pendientes desaparece)")
    jefe.reload(); jefe.wait_for_selector("#f-trabajo")
    ok("ventilador" in jefe.input_value("#f-trabajo"), "el jefe ve lo que escribió el técnico")
    ok(jefe.locator("#equipos .equipo [data-eq=serie]").first.input_value() == "X4Y12345", "el jefe ve el equipo agregado")

    # --- sin conexión: se guarda en el teléfono y se envía al volver
    ct.set_offline(True)
    tec.fill("#f-obs", "Cliente solicita informe"); tec.locator("#f-obs").blur(); tec.wait_for_timeout(300)
    ok("1 cambio por enviar" in tec.inner_text("#banner") and "Sin conexión" in tec.inner_text("#banner"), "sin señal: queda en cola con aviso")
    tec.fill("#f-falla", "Se apaga a los 10 minutos (según el técnico)"); tec.locator("#f-falla").blur(); tec.wait_for_timeout(300)
    # mientras tanto, el jefe cambia el mismo campo
    jefe.fill("#f-falla", "Se apaga solo, ya se probó otro cable"); jefe.locator("#f-falla").blur(); jefe.wait_for_timeout(600)
    ct.set_offline(False)
    tec.wait_for_selector(".conflicto", timeout=15000)
    ok("Falla reportada" in tec.inner_text(".conflicto") and "ya se probó otro cable" in tec.inner_text(".conflicto"), "al volver la señal, el choque de ediciones se avisa")
    tec.screenshot(path="/tmp/pwa_conflicto.png", full_page=True)
    jefe.reload(); jefe.wait_for_selector("#f-obs")
    ok("informe" in jefe.input_value("#f-obs"), "lo que no chocó (observaciones) sí llegó")
    tec.click("[data-resolver=mio]"); tec.wait_for_function("() => document.querySelector('#banner').hidden", timeout=15000)
    jefe.reload(); jefe.wait_for_selector("#f-falla")
    ok("10 minutos" in jefe.input_value("#f-falla"), "'Usar el mío' aplica la versión del técnico")

    # --- terminar, PDF e historial
    tec.click("[data-accion=terminar]"); tec.wait_for_selector(".chip.e-terminado", timeout=10000)
    ok(True, "el técnico termina el caso")
    with tec.expect_response(lambda r: "/pdf" in r.url) as info:
        with tec.context.expect_page() as nueva:
            tec.click("#pdf")
    ok(info.value.status == 200 and info.value.headers.get("content-type", "").startswith("application/pdf"), "el PDF se genera desde el teléfono")
    nueva.value.close()
    tec.goto(tec.url.split("#")[0] + "#/historial/" + re.search(r"caso/(\d+)", tec.url).group(1) if "#/caso/" in tec.url else BASE)
    tec.wait_for_selector(".hist")
    ok(tec.locator(".hist").count() >= 6 and "inició la atención" in tec.inner_text("#vista"), "el historial muestra lo ocurrido")
    tec.screenshot(path="/tmp/pwa_historial.png", full_page=True)

    # --- jefe: reabrir (con motivo) y anular
    jefe.reload(); jefe.wait_for_selector("[data-accion=reabrir]")
    jefe.click("[data-accion=reabrir]"); jefe.wait_for_selector(".chip.e-en_atencion", timeout=10000)
    ok(True, "el jefe reabre el caso con motivo")
    ok(tec.evaluate("() => !!navigator.serviceWorker"), "el navegador soporta service worker")
    tec.reload(); tec.wait_for_timeout(1500)
    ok(tec.evaluate("async () => (await caches.keys()).length > 0"), "la aplicación quedó guardada para abrir sin señal")
    ct.set_offline(True); tec.reload(); tec.wait_for_selector("#vista", timeout=8000); tec.wait_for_timeout(800)
    ok(tec.inner_text("#vista").strip() != "", "la aplicación abre sin conexión y muestra lo guardado")
    ct.set_offline(False)
    b.close()
print("\nRESULTADO:", "TODO CORRECTO" if not fallos else f"{len(fallos)} FALLO(S): {fallos}")
sys.exit(1 if fallos else 0)
