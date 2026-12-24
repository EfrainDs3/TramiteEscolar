"""Importación inicial del prototipo SQLite. Nunca modifica el archivo de origen."""
import sqlite3
from contextlib import closing

from psycopg import sql

from datos import TABLAS


def importar_sqlite(db, ruta):
    with closing(sqlite3.connect(ruta.resolve().as_uri() + "?mode=ro", uri=True)) as origen:
        origen.execute("BEGIN")
        if origen.execute("PRAGMA integrity_check").fetchone() != ("ok",):
            raise ValueError("La base anterior no superó la comprobación de integridad.")
        if origen.execute("PRAGMA foreign_key_check").fetchone():
            raise ValueError("La base anterior contiene referencias inválidas.")
        tablas = {r[0] for r in origen.execute("SELECT name FROM sqlite_master WHERE type='table'")
                  if not r[0].startswith("sqlite_")}
        if tablas != set(TABLAS) or not origen.execute("SELECT 1 FROM empresa").fetchone():
            raise ValueError("El archivo anterior está vacío o tiene un esquema distinto.")
        for tabla in TABLAS:
            copiar_tabla(origen, db, tabla)


def copiar_tabla(origen, db, tabla):
    columnas = db.execute("""
        SELECT column_name,is_identity FROM information_schema.columns
        WHERE table_schema=current_schema() AND table_name=%s ORDER BY ordinal_position
    """, (tabla,)).fetchall()
    filas = origen.execute(f'SELECT * FROM "{tabla}"')
    if [d[0] for d in filas.description] != [c["column_name"] for c in columnas]:
        raise ValueError(f"Columnas incompatibles en {tabla}.")
    nombre = sql.Identifier(tabla)
    total = 0
    with db.cursor() as cursor, cursor.copy(sql.SQL("COPY {} FROM STDIN").format(nombre)) as copia:
        for fila in filas:
            copia.write_row(fila)
            total += 1
    cantidad = db.execute(sql.SQL("SELECT count(*) AS n FROM {}").format(nombre)).fetchone()["n"]
    if cantidad != total:
        raise ValueError(f"Faltan filas en {tabla}.")
    for columna in columnas:
        if columna["is_identity"] == "YES":
            campo = sql.Identifier(columna["column_name"])
            siguiente = db.execute(sql.SQL("SELECT coalesce(max({}),0)+1 AS n FROM {}")
                                   .format(campo, nombre)).fetchone()["n"]
            db.execute(sql.SQL("ALTER TABLE {} ALTER COLUMN {} RESTART WITH {}")
                       .format(nombre, campo, sql.Literal(siguiente)))
