#!/usr/bin/env python3
"""Pasa el inventario de la base SQLite (versión anterior) a PostgreSQL.

Uso (dentro de Docker, con la pila ya iniciada):

    docker compose run --rm app python migrar_a_postgres.py /importar/inventario.db

Opciones:
    --simular   solo lee y valida el archivo SQLite; no toca PostgreSQL.

Requisitos: PostgreSQL recién creado (sin productos). Conserva los números (id) de cada
registro, de modo que las fotos y las referencias siguen funcionando.
"""
import os
import sqlite3
import sys
from datetime import datetime
from zoneinfo import ZoneInfo

ZONA = ZoneInfo(os.environ.get("INVENTARIO_TZ", "America/Lima"))

# tabla en PostgreSQL -> (tabla en SQLite, columnas, columnas de fecha)
TABLAS = [
    ("comun.usuarios", "usuarios", ["id", "usuario", "nombre", "clave_hash", "rol", "activo"], []),
    ("inventario.categorias", "categorias", ["id", "nombre"], []),
    ("inventario.marcas", "marcas", ["id", "nombre"], []),
    ("inventario.productos", "productos",
     ["id", "categoria_id", "subtipo", "marca_id", "modelo", "numero_parte", "descripcion", "foto",
      "costo_aprox", "en_remate", "revisar", "origen", "item_original", "creado"], ["creado"]),
    ("inventario.existencias", "existencias", ["id", "producto_id", "condicion", "ubicacion"], []),
    ("inventario.movimientos", "movimientos",
     ["id", "existencia_id", "tipo", "cantidad", "fecha", "usuario_id", "nota"], ["fecha"]),
    ("inventario.prestamos", "prestamos",
     ["id", "existencia_id", "cantidad", "destinatario", "fecha_salida", "fecha_devolucion", "usuario_id", "nota"],
     ["fecha_salida", "fecha_devolucion"]),
]


def a_fecha(texto):
    """'2026-10-29 19:55:00' (hora local, como la guardaba SQLite) -> datetime con zona horaria."""
    if not texto:
        return None
    return datetime.strptime(str(texto)[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=ZONA)


def leer(origen):
    lit = sqlite3.connect(origen)
    lit.row_factory = sqlite3.Row
    datos = {}
    for destino, tabla, columnas, fechas in TABLAS:
        filas = []
        for r in lit.execute(f"SELECT {', '.join(columnas)} FROM {tabla} ORDER BY id"):
            fila = []
            for col in columnas:
                v = r[col]
                if col in fechas:
                    v = a_fecha(v)
                fila.append(v)
            filas.append(tuple(fila))
        datos[destino] = filas
    lit.close()
    return datos


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    simular = "--simular" in sys.argv
    origen = args[0] if args else "/importar/inventario.db"
    if not os.path.exists(origen):
        sys.exit(f"No se encuentra el archivo SQLite: {origen}")

    datos = leer(origen)
    print("Leído de SQLite:")
    for destino, filas in datos.items():
        print(f"  {destino}: {len(filas)} filas")
    unidades = sum(f[3] for f in datos["inventario.movimientos"])
    print(f"  Unidades en stock (suma de movimientos): {unidades}")
    if simular:
        print("\nSimulación terminada: el archivo se puede leer y convertir sin errores.")
        return

    import psycopg
    with psycopg.connect("", options="-c search_path=inventario,comun") as con:
        ya = con.execute("SELECT COUNT(*) FROM inventario.productos").fetchone()[0]
        if ya:
            sys.exit(f"PostgreSQL ya tiene {ya} productos. Esta migración es para una base vacía.\n"
                     "Para empezar de nuevo (BORRA todo): docker compose down -v  y luego  docker compose up -d")
        with con.cursor() as cur:
            for destino, _, columnas, _ in TABLAS:
                filas = datos[destino]
                if not filas:
                    continue
                marcas = ", ".join(["%s"] * len(columnas))
                cur.executemany(f"INSERT INTO {destino} ({', '.join(columnas)}) VALUES ({marcas})", filas)
                print(f"Cargado {destino}: {len(filas)}")
            # los ids se copiaron tal cual: se avanzan las secuencias para que los nuevos registros no choquen
            for destino, _, _, _ in TABLAS:
                cur.execute(
                    f"SELECT setval(pg_get_serial_sequence('{destino}', 'id'), "
                    f"COALESCE((SELECT MAX(id) FROM {destino}), 1), "
                    f"(SELECT MAX(id) FROM {destino}) IS NOT NULL)")
            # comprobación
            cur.execute("SELECT COALESCE(SUM(cantidad), 0) FROM inventario.movimientos")
            total_pg = cur.fetchone()[0]
        if total_pg != unidades:
            con.rollback()
            sys.exit(f"ERROR: las unidades no coinciden (SQLite {unidades} / PostgreSQL {total_pg}). No se guardó nada.")
        con.commit()
    print(f"\nMigración terminada. Unidades en stock: {total_pg} (coincide con SQLite).")
    print("Siguiente paso: docker compose run --rm app python app.py crear-usuario admin admin")


if __name__ == "__main__":
    main()
