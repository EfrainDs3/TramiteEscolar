"""Padrón de alumnos. El remitente y el alumno pueden ser personas distintas."""
import re

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for
from psycopg.errors import UniqueViolation

from datos import auditar

alumnos = Blueprint("alumnos", __name__, url_prefix="/alumnos")


@alumnos.before_request
def solo_administrador():
    if not g.admin:
        abort(403)


def alumno_activo(dni):
    if not dni:
        return None
    fila = g.db.execute("SELECT id FROM alumnos WHERE dni=%s AND activo FOR SHARE", (dni,)).fetchone()
    if not fila:
        raise ValueError("No hay un alumno activo con ese DNI. Revisa el padrón de alumnos.")
    return fila["id"]


@alumnos.get("")
def listado():
    q = request.args.get("q", "").strip()[:120]
    pagina = max(1, request.args.get("pagina", 1, type=int))
    criterio = """FROM alumnos WHERE strpos(normalizar(concat_ws(' ',dni,nombre,apellido_paterno,
                  apellido_materno)), normalizar(%s)) > 0"""
    total = g.db.execute("SELECT count(*) AS n " + criterio, (q,)).fetchone()["n"]
    paginas = max(1, (total + 19) // 20)
    pagina = min(pagina, paginas)
    filas = g.db.execute("""SELECT id,dni,nombre,apellido_paterno,apellido_materno,activo """
                         + criterio + """ ORDER BY activo DESC,apellido_paterno,nombre,id
                         LIMIT 20 OFFSET %s""", (q, (pagina-1)*20)).fetchall()
    return render_template("alumnos.html", filas=filas, total=total, pagina=pagina, paginas=paginas, q=q)


def validar(campos):
    if not re.fullmatch("[0-9]{8}", campos["dni"]):
        return "El DNI debe tener ocho dígitos."
    if not campos["nombre"] or not campos["apellido_paterno"]:
        return "Indica los nombres y el primer apellido."
    if any(len(v) > limite for v, limite in zip(campos.values(), (8, 80, 80, 80, 20, 150, 200))):
        return "Revisa la longitud de los campos."
    if campos["email"] and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", campos["email"]):
        return "Revisa el correo electrónico."
    if campos["celular"] and not re.fullmatch(r"\+?[0-9][0-9 -]{5,19}", campos["celular"]):
        return "Revisa el número de teléfono."


@alumnos.route("/nuevo", methods=["GET", "POST"])
@alumnos.route("/<int:id>", methods=["GET", "POST"])
def ficha(id=None):
    alumno = None
    error = None
    relacionados = []
    if id is not None:
        bloqueo = " FOR UPDATE" if request.method == "POST" else ""
        alumno = g.db.execute("SELECT * FROM alumnos WHERE id=%s" + bloqueo, (id,)).fetchone()
        if not alumno:
            abort(404)
        relacionados = g.db.execute("""SELECT doc_correlativo,documento_id,doc_asunto FROM documento
                                       WHERE alumno_id=%s ORDER BY doc_correlativo DESC""", (id,)).fetchall()
    datos = alumno or {}
    if request.method == "POST":
        if alumno and request.form.get("version", type=int) != alumno["version"]:
            abort(409)
        accion = request.form.get("accion")
        if accion in ("archivar", "reactivar") and alumno:
            activo = accion == "reactivar"
            g.db.execute("UPDATE alumnos SET activo=%s,version=version+1 WHERE id=%s", (activo, id))
            mensaje = "Alumno reactivado" if activo else "Alumno archivado"
        elif accion == "guardar":
            datos = {k: request.form.get(k, "").strip() for k in
                     ("dni", "nombre", "apellido_paterno", "apellido_materno", "celular", "email", "direccion")}
            error = validar(datos)
            if not error:
                try:
                    with g.db.transaction():
                        if alumno:
                            g.db.execute("""UPDATE alumnos SET dni=%s,nombre=%s,apellido_paterno=%s,
                                apellido_materno=%s,celular=%s,email=%s,direccion=%s,version=version+1
                                WHERE id=%s""", (*datos.values(), id))
                            mensaje = "Alumno actualizado"
                        else:
                            id = g.db.execute("""INSERT INTO alumnos(dni,nombre,apellido_paterno,
                                apellido_materno,celular,email,direccion) VALUES (%s,%s,%s,%s,%s,%s,%s)
                                RETURNING id""", tuple(datos.values())).fetchone()["id"]
                            mensaje = "Alumno registrado"
                except UniqueViolation:
                    error = "El DNI ya está registrado. Revisa también los alumnos archivados."
        else:
            abort(400)
        if not error:
            auditar(g.usuario, mensaje, f"Alumno {id}")
            g.db.commit()
            flash(mensaje + ".")
            return redirect(url_for("alumnos.ficha", id=id))
    return render_template("alumno.html", alumno=alumno, datos=datos, relacionados=relacionados,
                           error=error), 400 if error else 200
