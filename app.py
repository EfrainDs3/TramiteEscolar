import os
import re
import secrets
import psycopg
from datetime import datetime, timedelta, timezone

from flask import Flask, abort, flash, g, redirect, render_template, request, url_for
from werkzeug.exceptions import HTTPException

from acceso import acceso
from alumnos import alumno_activo, alumnos
from archivos import LIMITE_PDF, descargar, guardar_pdf, recibir_pdf
from internos import internos
from datos import RAIZ, desconectar, mover, pares, plazo, preparar_base, registrar

app = Flask(__name__)
app.config.update(
    ESQUEMA="escolar",
    SECRET_KEY=os.environ.get("TRAMITE_SECRET_KEY") or secrets.token_bytes(32),
    MAX_CONTENT_LENGTH=LIMITE_PDF + 100_000,
    MAX_FORM_PARTS=40,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_HTTPONLY=True,
    PERMANENT_SESSION_LIFETIME=timedelta(hours=8),
)
app.register_blueprint(acceso)
app.register_blueprint(alumnos)
app.register_blueprint(internos)
app.teardown_appcontext(desconectar)

ESTADOS = ("Pendiente", "En trámite", "Atendido")
POR_PAGINA = 12


def init(origen=None):
    with app.test_request_context():
        preparar_base(origen)


@app.after_request
def cabeceras(response):
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
    )
    return response


@app.errorhandler(HTTPException)
def mostrar_error(exc):
    mensajes = {
        400: "Revisa los datos del formulario.",
        403: "Tu cuenta no tiene permiso para esta operación.",
        404: "No encontramos la página o el expediente en tu bandeja.",
        405: "Esta acción no está disponible.",
        409: "Los datos cambiaron. Actualiza la página antes de continuar.",
        413: "El formulario es demasiado grande. El PDF puede pesar hasta 5 MB.",
    }
    mensaje = mensajes.get(exc.code, "No se pudo completar la solicitud.")
    if exc.description != type(exc).description and exc.code in (400, 403, 409):
        mensaje = exc.description
    respuesta = exc.get_response()
    respuesta.set_data(render_template("error.html", codigo=exc.code, mensaje=mensaje))
    return respuesta


@app.errorhandler(psycopg.OperationalError)
def error_base(exc):
    app.logger.warning("PostgreSQL no disponible (%s)", type(exc).__name__)
    return render_template("error.html", codigo=503,
                           mensaje="La base está ocupada o desconectada. Revisa Docker y vuelve a intentarlo."), 503


@app.template_filter("fecha")
def fecha(valor):
    return valor.strftime("%d/%m/%Y")


@app.context_processor
def contexto():
    return dict(estados=ESTADOS, hoy=datetime.now(timezone.utc).date())


def areas_activas():
    return pares("SELECT area_cod,area_nombre FROM area WHERE area_estado='Activo' ORDER BY area_cod")


def alcance():
    if g.admin:
        return "1=1", []
    return "d.area_id=%s", [g.usuario["area_id"]]


def procesar_registro(areas, tipos):
    form = request.form
    nombre = form.get("nombre", "").strip()
    dni = form.get("dni", "").strip()
    numero = form.get("numero", "").strip()
    asunto = form.get("texto", "").strip()
    tipo = form.get("tipo", type=int)
    folios = form.get("folios", type=int)
    area = form.get("area", type=int)
    if not 1 <= len(nombre) <= 150:
        return "Escribe el nombre del remitente (máximo 150 caracteres)."
    if dni and not re.fullmatch("[0-9]{8}", dni):
        return "El DNI debe tener ocho dígitos o quedar en blanco."
    if len(numero) > 15:
        return "El número de documento admite hasta 15 caracteres."
    if not folios or not 1 <= folios <= 9999:
        return "Indica entre 1 y 9999 folios."
    if not 1 <= len(asunto) <= 255:
        return "Escribe el asunto (máximo 255 caracteres)."
    if tipo not in tipos or area not in areas:
        return "Selecciona un tipo de documento y un área disponibles."
    try:
        pdf = recibir_pdf()
        alumno = alumno_activo(form.get("alumno_dni", "").strip())
    except ValueError as exc:
        return str(exc)
    secuencia, codigo = registrar(asunto, nombre, tipo, area, dni, folios, numero, g.usuario, alumno=alumno)
    if pdf:
        guardar_pdf(codigo, pdf)
    g.db.commit()
    flash(f"Expediente {codigo} registrado.")
    return secuencia


@app.route("/", methods=["GET", "POST"])
def index():
    areas = areas_activas()
    tipos = pares("""
        SELECT tipodocumento_id,tipodo_descripcion FROM tipo_documento
        JOIN tipo_documento_plazo USING(tipodocumento_id)
        WHERE tipodo_estado='Activo' AND dias_habiles>0 ORDER BY tipodocumento_id
    """)
    error = None
    if request.method == "POST":
        if not g.admin:
            abort(403)
        resultado = procesar_registro(areas, tipos)
        if isinstance(resultado, int):
            return redirect(url_for("expediente", id=resultado))
        error = resultado

    q = request.args.get("q", "").strip()[:120]
    estado = request.args.get("estado", "")
    area = request.args.get("area", type=int)
    pagina = request.args.get("pagina", 1, type=int)
    if estado and estado not in ESTADOS:
        abort(400)
    where, params = alcance()
    resumen = pares(f"""
        SELECT doc_estatus,count(*) FROM documento d WHERE {where} GROUP BY doc_estatus
    """, params)
    total = sum(resumen.values())
    if q:
        where += """ AND strpos(normalizar(d.documento_id || ' ' || d.doc_asunto || ' ' ||
                    d.doc_nombreremitente || ' ' || coalesce(d.doc_nrodocumento,'') || ' ' ||
                    t.tipodo_descripcion || ' ' || a.area_nombre), normalizar(%s)) > 0"""
        params.append(q)
    if estado:
        where += " AND d.doc_estatus=%s"
        params.append(estado)
    if area is not None:
        if area not in areas:
            abort(400)
        where += " AND d.area_id=%s"
        params.append(area)
    consulta = f"""
        FROM documento d JOIN area a ON d.area_id=a.area_cod
        JOIN tipo_documento t USING(tipodocumento_id)
        LEFT JOIN tipo_documento_plazo p USING(tipodocumento_id)
        WHERE {where}
    """
    cantidad = g.db.execute("SELECT count(*) AS cantidad " + consulta, params).fetchone()["cantidad"]
    paginas = max(1, (cantidad + POR_PAGINA - 1) // POR_PAGINA)
    pagina = min(max(1, pagina), paginas)
    filas = g.db.execute("""
        SELECT d.doc_correlativo,d.documento_id,d.doc_asunto,d.doc_nombreremitente,d.doc_estatus,
               a.area_nombre,t.tipodo_descripcion,d.doc_fecharegistro,
               p.dias_habiles
        """ + consulta + " ORDER BY d.doc_correlativo DESC LIMIT %s OFFSET %s",
        [*params, POR_PAGINA, (pagina-1)*POR_PAGINA]).fetchall()
    for fila in filas:
        fila["vence"] = plazo(fila["doc_fecharegistro"], fila["dias_habiles"])
    return render_template("index.html", filas=filas, total=total, resumen=resumen, q=q,
                           estado=estado, area=area, pagina=pagina, paginas=paginas, cantidad=cantidad,
                           areas=areas, tipos=tipos, error=error), 400 if error else 200


@app.get("/adjuntos/<int:id>")
def adjunto(id):
    where, params = alcance()
    pdf = g.db.execute(f"""SELECT a.nombre,a.contenido FROM adjunto a
                           JOIN documento d USING(documento_id)
                           WHERE {where} AND a.id=%s""", [*params, id]).fetchone()
    if not pdf:
        abort(404)
    return descargar(pdf["nombre"], pdf["contenido"])


@app.route("/<int:id>/expediente", methods=["GET", "POST"])
def expediente(id):
    if not 1 <= id <= 99999999:
        abort(404)
    where, params = alcance()
    bloqueo = "FOR UPDATE OF d" if request.method == "POST" else ""
    doc = g.db.execute(f"""
        SELECT d.*,a.area_nombre,t.tipodo_descripcion,
               p.dias_habiles
        FROM documento d JOIN area a ON d.area_id=a.area_cod
        JOIN tipo_documento t USING(tipodocumento_id)
        LEFT JOIN tipo_documento_plazo p USING(tipodocumento_id)
        WHERE {where} AND doc_correlativo=%s {bloqueo}
    """, [*params, id]).fetchone()
    if not doc:
        abort(404)
    doc["vence"] = plazo(doc["doc_fecharegistro"], doc["dias_habiles"])
    historial = g.db.execute("""
        SELECT m.*,o.area_nombre AS origen,a.area_nombre AS destino,u.usu_usuario
        FROM movimiento m LEFT JOIN area o ON o.area_cod=m.area_origen_id
        LEFT JOIN area a ON a.area_cod=m.areadestino_id LEFT JOIN usuario u ON u.usu_id=m.usuario_id
        WHERE documento_id=%s ORDER BY movimiento_id DESC
    """, (doc["documento_id"],)).fetchall()
    areas = areas_activas()
    archivos = g.db.execute("""SELECT a.id,a.nombre,a.creado,u.usu_usuario FROM adjunto a
        JOIN usuario u ON u.usu_id=a.usuario_id WHERE a.documento_id=%s ORDER BY a.id DESC""",
        (doc["documento_id"],)).fetchall()
    alumno = g.db.execute("""SELECT id,dni,concat_ws(' ',nombre,apellido_paterno,apellido_materno) AS nombres
                              FROM alumnos WHERE id=%s""", (doc["alumno_id"],)).fetchone()
    interno = g.db.execute("""SELECT i.id,i.codigo FROM documento_interno i
        JOIN documento_interno_destino p ON p.interno_id=i.id
        WHERE p.documento_id=%s AND p.es_copia=0""", (doc["documento_id"],)).fetchone()
    error = None
    if request.method == "POST":
        form = request.form
        if (doc["doc_estatus"] == "Atendido" or not historial
                or form.get("version") != str(historial[0]["movimiento_id"])):
            abort(409, "El expediente cambió o ya fue atendido. Vuelve a abrirlo desde la bandeja.")
        accion = form.get("accion")
        nota = form.get("texto", "").strip()
        origen = doc["area_id"]
        cerrar = accion == "cerrar"
        destino = origen if cerrar else form.get("area", type=int)
        if accion == "adjuntar":
            try:
                archivo = recibir_pdf()
            except ValueError as exc:
                error = str(exc)
            else:
                if not archivo:
                    error = "Selecciona un archivo PDF."
                else:
                    guardar_pdf(doc["documento_id"], archivo)
                    g.db.commit()
                    flash("PDF adjuntado.")
                    return redirect(url_for("expediente", id=id))
        elif accion not in ("derivar", "cerrar"):
            error = "Selecciona una acción válida."
        elif not 1 <= len(nota) <= 255:
            error = "Escribe una nota o respuesta de hasta 255 caracteres."
        elif not cerrar and (destino not in areas or destino == origen):
            error = "Selecciona otra área para derivar."
        else:
            mover(doc["documento_id"], origen, destino, "Atendido" if cerrar else "En trámite", nota, g.usuario)
            g.db.commit()
            flash("Expediente atendido." if cerrar else f"Expediente derivado a {areas[destino]}.")
            if not g.admin and not cerrar:
                return redirect(url_for("index"))
            return redirect(url_for("expediente", id=id))
    return render_template("expediente.html", doc=doc, historial=historial,
                           archivos=archivos, alumno=alumno, interno=interno,
                           areas=areas, error=error), 400 if error else 200


if __name__ == "__main__":
    anterior = RAIZ / "demo.db"
    init(anterior if anterior.is_file() else None)
    app.run(host="127.0.0.1", port=5000)
