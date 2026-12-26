# Inventario de almacén — versión PostgreSQL con Docker

Base de datos PostgreSQL + aplicación web de inventario, cada una en su contenedor.
Pensada para que otros programas de la empresa (informes, servicio técnico…) usen la misma base.

> **Importante:** esta versión no pudo ejecutarse contra un PostgreSQL real al prepararla.
> Antes de usarla con datos reales, corre la verificación del paso 6 y prueba con una copia.
> La versión anterior (SQLite) sigue funcionando y no se toca.

## 1. Requisitos (una sola vez)

1. Windows 11 Pro o Home con virtualización activada, 16 GB de RAM recomendados.
2. **Docker Desktop** (docker.com) con WSL2. Al terminar la instalación:
   *Settings → General → «Start Docker Desktop when you sign in»*. Docker Desktop arranca cuando alguien
   inicia sesión en el equipo; configura el inicio de sesión automático o una tarea programada si el servidor
   debe levantar solo tras un reinicio.
3. Revisa las condiciones de licencia de Docker Desktop para tu empresa (gratis para empresas pequeñas).

## 2. Configurar

1. Copia esta carpeta al servidor (por ejemplo `C:\inventario_pg`).
2. Copia `.env.example` como `.env` y cambia las tres claves (solo letras y números).
   **No compartas el archivo `.env`.**

## 3. Iniciar

Doble clic en `iniciar.bat` (o `docker compose up -d --build` en una consola dentro de la carpeta).
La primera vez descarga PostgreSQL y construye la aplicación (varios minutos) y crea la base con su esquema.

## 4. Pasar los datos desde la versión SQLite

La carpeta `importar\` trae `inventario.db` (471 productos del Excel del 02-10-2026) y `datos\fotos\` sus fotos.

    docker compose run --rm app python migrar_a_postgres.py /importar/inventario.db

Comprueba que las unidades coincidan con la versión anterior (el script lo verifica y lo muestra).
Si ya venías usando la versión SQLite con movimientos y usuarios propios, copia tu `datos\inventario.db`
a `importar\inventario.db` y sus fotos a `datos\fotos\` antes de este paso.

## 5. Crear el primer administrador y entrar

    docker compose run --rm app python app.py crear-usuario admin admin

Abre `http://localhost:8000` (o `http://IP-DEL-SERVIDOR:8000` desde la red local o la VPN).
Permite el puerto 8000 en el firewall solo en la red privada; no lo expongas a internet.

## 6. Verificar (recomendado)

    docker compose --profile prueba run --rm verificar

Crea una base temporal, repite las pruebas de la aplicación (pantallas, roles, stock, préstamos, usuarios)
y prueba las reglas de la base (stock negativo, permisos por rol, función `registrar_movimiento`).
Debe terminar con `RESULTADO: TODO CORRECTO`. Si alguna línea dice `FALLA`, guárdala y compártela.
No toca tus datos.

## Servicio técnico (app móvil)

Este mismo paquete incluye el programa de servicio técnico (casos, técnicos asignados, PDF y app móvil).
Instrucciones en `servicio_tecnico/LEEME.md`. Requiere una clave más en `.env` (`DB_SERVICIO_PASSWORD`).

## Cómo se organiza la base

| Esquema | Qué contiene |
|---|---|
| `comun` | Usuarios y roles (compartidos por todos los programas). Vista `v_usuarios` sin claves. |
| `inventario` | Categorías, marcas, productos, existencias, movimientos y préstamos. |

- El stock **no se edita**: es la suma de los movimientos. Un disparador de la base impide dejar el stock
  por debajo de cero, sin importar qué programa lo intente.
- Los movimientos son un registro de auditoría: la aplicación solo puede agregar y consultar.
- Cada movimiento puede enlazarse a su origen con `referencia_tipo` y `referencia_id`
  (por ejemplo `reporte_servicio` / `ST-2026-0012`).

## Conectar otro programa al inventario

Datos de conexión: servidor `IP-DEL-SERVIDOR` (o `db` si corre en el mismo `docker-compose`), puerto `5432`,
base `inventario`. Para que PostgreSQL acepte conexiones de otros equipos, pon en `.env` la IP de la VPN del
servidor en `DB_BIND` y reinicia (`iniciar.bat`). Con `127.0.0.1` solo acepta conexiones desde el propio servidor.

**Un usuario de base de datos por programa.** Como administrador de la base:

    docker compose exec db psql -U inventario_admin -d inventario

    -- programa que solo consulta
    CREATE ROLE reportes LOGIN PASSWORD 'una_clave_larga' IN ROLE rol_lectura;
    -- programa que además descuenta o suma stock
    CREATE ROLE servicio_tecnico LOGIN PASSWORD 'otra_clave_larga' IN ROLE rol_movimientos;

Lo que pueden hacer esos roles:

    SELECT * FROM inventario.v_productos WHERE marca = 'Extron';
    SELECT existencia_id, modelo, condicion, stock FROM inventario.v_existencias WHERE producto_id = 12;

    -- solo rol_movimientos: descuenta 2 unidades y deja la referencia al reporte
    SELECT inventario.registrar_movimiento(
        340, 'salida', 2, NULL, 'Repuesto usado en visita', 'reporte_servicio', 'ST-2026-0012');

No pueden leer las tablas directamente ni insertar movimientos por su cuenta: todo pasa por las vistas y la función,
así las reglas de stock se cumplen siempre. Para los esquemas de nuevos programas usa un esquema propio
(`CREATE SCHEMA informes;`) y da permisos solo sobre ese esquema.

## Copias de seguridad

Doble clic en `respaldar.bat` (o prográmalo en el Programador de tareas, una vez al día).
Crea `respaldos\inventario_FECHA.dump` y borra las de más de 30 días. Las fotos están en `datos\fotos\`.
Copia **ambas carpetas fuera del servidor** (otro equipo o la nube).

Restaurar una copia (reemplaza lo que haya):

    docker compose exec -T db pg_restore -U inventario_admin -d inventario --clean --if-exists /respaldos/ARCHIVO.dump

## Comandos útiles

| Qué | Comando |
|---|---|
| Ver estado | `docker compose ps` |
| Ver registros de la app | `docker compose logs -f app` |
| Detener | `detener.bat` o `docker compose stop` |
| Actualizar la aplicación tras cambios de código | `docker compose up -d --build` |
| Borrar TODO y empezar de cero (¡pierde la base!) | `docker compose down -v` |

Los scripts de `db\init\` solo se ejecutan cuando la base se crea por primera vez (volumen vacío).
Si cambias el esquema después, hazlo con migraciones (`ALTER TABLE …`), no editando esos archivos.

## Mover todo a otro servidor (Linux o Windows Server)

Instala Docker en el equipo nuevo, copia esta carpeta, restaura la última copia `.dump` (comando anterior) y las fotos.
Nada del código cambia.

## Notas sobre los datos migrados

- 4 hojas del Excel → ubicaciones: Almacén - Equipos, Almacén - Cables, Activo fijo y Caja.
- Los 7 productos de **Por revisar** y los préstamos mencionados en el Excel (que no se cargaron como préstamos)
  siguen pendientes de revisión manual.
- Hay 320 categorías porque el Excel es muy específico en «Tipo»; conviene unificarlas.
