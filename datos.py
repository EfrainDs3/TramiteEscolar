"""Persistencia de expedientes y preparación de la base local."""
import sqlite3
import unicodedata
from datetime import date, timedelta
from pathlib import Path

from flask import current_app, g, request


def normalizar(texto):
    return "".join(c for c in unicodedata.normalize("NFD", texto.casefold())
                   if not unicodedata.combining(c))


def plazo(fecha, dias):
    inicio = date.fromisoformat(fecha[:10])
    if inicio.weekday() >= 5:
        inicio -= timedelta(days=inicio.weekday() - 4)
    semanas, resto = divmod(dias, 5)
    return inicio + timedelta(days=7 * semanas + resto + (2 if inicio.weekday() + resto >= 5 else 0))


def conectar():
    if "db" not in g:
        g.db = sqlite3.connect(current_app.config["DB"])
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys=ON")
        g.db.create_function("normalizar", 1, normalizar, deterministic=True)
        g.db.create_function("plazo", 2, lambda f, d: plazo(f, d).isoformat(), deterministic=True)
    return g.db


def desconectar(error):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def mover(codigo, origen, destino, estado, nota, actor):
    db = conectar()
    db.execute("""UPDATE documento SET area_id=?, area_destino=?, doc_estatus=?
                  WHERE documento_id=?""", (destino, destino, estado, codigo))
    db.execute("""INSERT INTO movimiento(documento_id,area_origen_id,areadestino_id,
                  mov_descripcion,mov_estatus,usuario_id) VALUES (?,?,?,?,?,?)""",
               (codigo, origen, destino, nota, estado, actor["usu_id"]))
    db.execute("""INSERT INTO auditoria(usuario_id,usuario,accion,detalle,documento_id,ip,navegador)
                  VALUES (?,?,?,?,?,?,?)""",
               (actor["usu_id"], actor["usu_usuario"], estado, nota, codigo,
                request.remote_addr, str(request.user_agent)[:120]))


def registrar(asunto, nombre, tipo, area, dni, folios, numero, actor):
    db = conectar()
    secuencia, anio = db.execute(
        "SELECT coalesce(max(doc_correlativo),0)+1, strftime('%Y','now') FROM documento"
    ).fetchone()
    codigo = f"{anio}{secuencia:08d}"
    db.execute("""INSERT INTO documento(documento_id,doc_correlativo,doc_asunto,doc_nombreremitente,
                  tipodocumento_id,area_id,doc_dniremitente,doc_folio,doc_nrodocumento,sedeid,area_origen)
                  VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
               (codigo, secuencia, asunto, nombre, tipo, area, dni, folios, numero,
                actor["sede_id"], actor["area_id"]))
    mover(codigo, actor["area_id"], area, "Pendiente", "Registro en mesa de partes", actor)
    return secuencia, codigo


def preparar_base():
    db = conectar()
    esquema = Path(__file__).with_name("modelo.sql").read_text(encoding="utf-8")
    with db:
        db.execute("BEGIN IMMEDIATE")
        tablas = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not tablas:
            # executescript haría un commit implícito antes de cargar los ejemplos.
            sentencia = ""
            for linea in esquema.splitlines(keepends=True):
                sentencia += linea
                if sqlite3.complete_statement(sentencia):
                    db.execute(sentencia)
                    sentencia = ""
            if sentencia.strip():
                raise ValueError("Sentencia incompleta en modelo.sql")
        elif not {"documento", "usuario", "area", "empresa"}.issubset(tablas):
            raise RuntimeError("Esquema incompleto. Revisa la base antes de iniciar.")
        sql = db.execute("SELECT sql FROM sqlite_master WHERE name='documento'").fetchone()[0]
        if "En trámite" not in sql:
            raise RuntimeError("Esquema incompatible. Conserva una copia y revisa la sección de recuperación del README.")
        if db.execute("SELECT 1 FROM empresa LIMIT 1").fetchone():
            return
        if db.execute("SELECT 1 FROM documento UNION ALL SELECT 1 FROM usuario LIMIT 1").fetchone():
            raise RuntimeError("Falta la institución en una base con datos. Revisa la configuración.")
        cargar_ejemplos(db)


def cargar_ejemplos(db):
    db.execute("INSERT INTO empresa(emp_razon) VALUES ('I.E. Santa Rosa')")
    db.execute("INSERT INTO sede(sede_nombre) VALUES ('Sede central')")
    db.execute("""INSERT INTO area(area_nombre) VALUES ('Mesa de partes'),('Dirección'),
                  ('Secretaría'),('Coordinación académica')""")
    db.execute("""INSERT INTO tipo_documento(tipodo_descripcion)
                  VALUES ('Solicitud'),('Oficio'),('Informe'),('Memorando')""")
    db.execute("INSERT INTO tipo_documento_plazo VALUES (1,5),(2,3),(3,7),(4,2)")
    db.execute("INSERT INTO empleado(emple_nombre,sedeid) VALUES ('Ana Torres',1)")
    db.execute("""INSERT INTO usuario(usu_usuario,empleado_id,area_id,sede_id,empresa_id,usu_rol,usu_estatus)
                  VALUES ('demo',1,1,1,1,'Demo','Inactivo')""")
    actor = db.execute("SELECT * FROM usuario WHERE usu_id=1").fetchone()
    ejemplos = [
        ("Actualización de datos de matrícula", "Sofía Paredes", 1, 3),
        ("Informe de asistencia escolar", "Luis Vega", 3, 4),
        ("Coordinación de feria de ciencias", "Red Educativa Sur", 2, 2),
        ("Traslado de estudiante", "Mario Reyes", 1, 3),
        ("Plan de tutoría del primer trimestre", "Rosa Castillo", 3, 4),
        ("Emisión de certificado de estudios", "Elena Flores", 1, 1),
    ]
    for i, (asunto, nombre, tipo, area) in enumerate(ejemplos):
        _, codigo = registrar(asunto, nombre, tipo, area, "", 1, "", actor)
        if i in (0, 2, 4):
            mover(codigo, area, 1, "En trámite", "Revisión en mesa de partes", actor)
        if i == 0:
            mover(codigo, 1, 1, "Atendido", "Datos actualizados", actor)
