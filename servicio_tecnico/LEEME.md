# Servicio técnico — API y app móvil (fase 1)

Casos de servicio técnico con jefe de servicio y técnicos asignados, historial de cambios,
PDF con el formato de la ficha y una app móvil instalable (PWA) que funciona con señal irregular.
Usa la misma base PostgreSQL y el mismo login que el inventario.

## Qué incluye esta fase

- **Casos:** el jefe de servicio crea el caso, elige cliente, asigna uno o más técnicos y puede editar todo.
  Los técnicos asignados ven y editan **solo sus casos** mientras no estén anulados.
- **Flujo:** Abierto → Asignado → En atención → Terminado (más Anulado). Cada técnico marca su propia hora de
  inicio y de salida. El jefe puede reabrir o anular, siempre con motivo.
- **Edición sin pisarse:** cada campo se guarda por separado. Si dos personas cambian el mismo campo, nadie
  pierde su texto: la app muestra «lo de ellos» y «lo tuyo» y se elige cuál conservar.
- **Sin señal:** los cambios de texto, equipos, inicio y salida se guardan en el teléfono y se envían solos al
  volver la conexión (con la hora real en que ocurrieron). La aplicación abre sin señal y muestra los casos
  vistos. Crear casos, asignar técnicos, terminar, anular y generar el PDF sí requieren conexión.
- **Historial:** quién cambió qué y cuándo, en cada caso.
- **PDF:** con el formato de tu ficha (logo, QR, condiciones, firmas, copias CLIENTE y EMPRESA), listo para
  imprimir y firmar en papel. Los casos anulados salen con marca de agua. Los datos de la empresa y las
  condiciones se editan en `empresa.json` sin tocar el código.
- **Búsqueda:** por cliente, serie, OT o número, sin importar tildes. También el historial por número de serie.
- **Clientes** (compartidos con otros programas) y **Personal** (papel y código de cada persona).

La numeración oficial de los reportes queda para más adelante: por ahora cada caso tiene un «número interno».
La firma en pantalla, la foto del reporte firmado en papel, los repuestos del inventario, las notificaciones
y la guía de remisión son las fases siguientes.

## Instalar (después de tener el inventario funcionando)

1. En `.env` agrega `DB_SERVICIO_PASSWORD` (mira `.env.example`).
2. Crea el esquema y la cuenta de base de datos (se puede repetir sin problema):

       docker compose --profile instalar run --rm servicio_instalar

3. Inicia el servicio:

       docker compose up -d --build

4. Crea a las personas en el **inventario** (pantalla *Usuarios*): jefe, técnicos y administración.
5. Dale su papel al primer jefe de servicio (los demás se asignan luego desde la app, pantalla *Personal*):

       docker compose run --rm servicio python app.py agregar-personal USUARIO jefe J-01

6. Verifica (recomendado, usa una base temporal):

       docker compose --profile prueba run --rm servicio_verificar

## Usar en los teléfonos

Abre `http://IP-DEL-SERVIDOR:8001` en Chrome (por la VPN si están fuera de la oficina).

> **Importante: HTTPS.** Chrome solo permite instalar la app, guardarla para abrirla sin señal (service worker)
> y compartir archivos desde una dirección **HTTPS** (o `localhost`). Con `http://` y una IP la app funciona como
> página web y la cola de cambios sin señal también, pero **no abre sin conexión ni se instala**. Para producción
> conviene publicarla con HTTPS: por ejemplo con los certificados que ofrece Tailscale para sus nombres internos,
> o con un proxy (Caddy) delante del puerto 8001.

Con HTTPS: menú de Chrome → «Instalar app» / «Agregar a pantalla de inicio».

## Datos de conexión de la API

La API vive en `/api/v1` y usa un token por dispositivo (`POST /api/v1/login` devuelve el token; se envía como
`Authorization: Bearer …`). Cada acceso se puede revocar. Una app nativa futura usaría exactamente esta API.

## Permisos de la cuenta de base de datos `servicio_app`

Solo puede leer/escribir las tablas de `servicio_tecnico`, leer `comun.usuarios` (necesario para verificar
las contraseñas del login compartido) y leer/crear clientes. No puede borrar casos ni historial, ni leer las
tablas del inventario (eso llegará con la fase de repuestos, solo por las vistas y la función de movimientos).
