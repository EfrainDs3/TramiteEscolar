"""Persistencia de expedientes en PostgreSQL."""
from datetime import timedelta
from pathlib import Path

import psycopg
from flask import current_app, g, request
from psycopg import sql
from psycopg.rows import dict_row, tuple_row

RAIZ = Path(__file__).resolve().parent


# Orden de carga según las claves foráneas.
TABLAS = (
    "empresa", "sede", "area", "area_sigla", "empleado", "usuario", "alumnos",
    "tipo_documento", "tipo_documento_plazo", "documento", "movimiento",
    "auditoria", "documento_interno", "documento_interno_destino",
)


def abrir(esquema="escolar", *, row_factory=dict_row, autocommit=False):
    clave = (RAIZ / ".secrets" / "app_password").read_text(encoding="ascii").strip()
    db = psycopg.connect(
        host="127.0.0.1", port=55432, dbname="tramites", user="escolar",
        password=clave, connect_timeout=5, row_factory=row_factory,
        options="-c timezone=UTC -c lock_timeout=5000 -c statement_timeout=30000",
        autocommit=True,
    )
    db.execute(sql.SQL("SET search_path TO {}").format(sql.Identifier(esquema)))
    db.autocommit = autocommit
    return db


def conectar():
    if "db" not in g:
        g.db = abrir(current_app.config["ESQUEMA"])
    return g.db


def pares(consulta, params=()):
    with conectar().cursor(row_factory=tuple_row) as cursor:
        return dict(cursor.execute(consulta, params))


def plazo(fecha, dias):
    if not dias:
        return None
    inicio = fecha.date()
    if inicio.weekday() >= 5:
        inicio -= timedelta(days=inicio.weekday() - 4)
    semanas, resto = divmod(dias, 5)
    return inicio + timedelta(days=7 * semanas + resto + (2 if inicio.weekday() + resto >= 5 else 0))


def desconectar(error):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def mover(codigo, origen, destino, estado, nota, actor):
    db = conectar()
    db.execute("""UPDATE documento SET area_id=%s, area_destino=%s, doc_estatus=%s
                  WHERE documento_id=%s""", (destino, destino, estado, codigo))
    db.execute("""INSERT INTO movimiento(documento_id,area_origen_id,areadestino_id,
                  mov_descripcion,mov_estatus,usuario_id) VALUES (%s,%s,%s,%s,%s,%s)""",
               (codigo, origen, destino, nota, estado, actor["usu_id"]))
    auditar(actor, estado, nota, codigo)


def auditar(actor, estado, nota, codigo=None):
    db = conectar()
    db.execute("""INSERT INTO auditoria(usuario_id,usuario,accion,detalle,documento_id,ip,navegador)
                  VALUES (%s,%s,%s,%s,%s,%s,%s)""",
               (actor["usu_id"], actor["usu_usuario"], estado, nota, codigo,
                request.remote_addr, str(request.user_agent)[:120]))


def registrar(asunto, nombre, tipo, area, dni, folios, numero, actor, *, alumno=None, interno=False):
    db = conectar()
    fila = db.execute("""
        SELECT nextval(pg_get_serial_sequence('documento','doc_correlativo')) AS correlativo,
               extract(year FROM current_date)::int AS anio
    """).fetchone()
    secuencia = fila["correlativo"]
    codigo = f"{fila['anio']}{secuencia:08d}"
    db.execute("""INSERT INTO documento(documento_id,doc_correlativo,doc_asunto,doc_nombreremitente,
                  tipodocumento_id,area_id,doc_dniremitente,doc_folio,doc_nrodocumento,sedeid,area_origen,alumno_id)
                  VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
               (codigo, secuencia, asunto, nombre, tipo, area, dni, folios, numero,
                actor["sede_id"], actor["area_id"], alumno))
    nota = "Emisión de documento interno" if interno else "Registro en mesa de partes"
    mover(codigo, actor["area_id"], area, "Pendiente", nota, actor)
    return secuencia, codigo


def preparar_base(origen=None):
    db = conectar()
    with db.transaction():
        db.execute("SELECT pg_advisory_xact_lock(310082)")
        tablas = {r["table_name"] for r in db.execute("""
            SELECT table_name FROM information_schema.tables
            WHERE table_schema=current_schema() AND table_type='BASE TABLE'
        """)}
        if tablas:
            faltantes = set(TABLAS) - tablas
            if faltantes:
                raise RuntimeError(f"Esquema incompleto. Faltan las tablas {sorted(faltantes)}.")
        else:
            db.execute((RAIZ / "modelo.sql").read_text(encoding="utf-8"))
            if origen is None:
                cargar_ejemplos(db)
            else:
                from migrar import importar_sqlite
                importar_sqlite(db, origen)
        db.execute((RAIZ / "ampliacion.sql").read_text(encoding="utf-8"))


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
