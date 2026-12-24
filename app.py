import os
import re
import secrets
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

from flask import Flask, abort, flash, g, redirect, render_template, request, url_for
from werkzeug.exceptions import HTTPException

from acceso import acceso
from datos import desconectar, mover, normalizar, preparar_base, registrar

app = Flask(__name__)
app.config.update(
    DB=Path(__file__).with_name("demo.db"),
    SECRET_KEY=os.environ.get("TRAMITE_SECRET_KEY") or secrets.token_bytes(32),
    MAX_CONTENT_LENGTH=100_000,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_HTTPONLY=True,
    PERMANENT_SESSION_LIFETIME=timedelta(hours=8),
)
app.register_blueprint(acceso)
app.teardown_appcontext(desconectar)

ESTADOS = ("Pendiente", "En trámite", "Atendido")
POR_PAGINA = 12


def init():
    with app.test_request_context():
        preparar_base()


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
        413: "El formulario es demasiado grande.",
    }
    mensaje = mensajes.get(exc.code, "No se pudo completar la solicitud.")
    if exc.description != type(exc).description and exc.code in (400, 403, 409):
        mensaje = exc.description
    respuesta = exc.get_response()
    respuesta.set_data(render_template("error.html", codigo=exc.code, mensaje=mensaje))
    return respuesta


@app.errorhandler(sqlite3.OperationalError)
def error_base(exc):
    if getattr(exc, "sqlite_errorcode", None) in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
        return render_template("error.html", codigo=503, mensaje="La base está ocupada. Inténtalo en unos segundos."), 503
    app.logger.exception("No se pudo consultar la base de expedientes")
    return render_template("error.html", codigo=500, mensaje="No se pudo acceder a los datos."), 500


@app.template_filter("fecha")
def fecha(valor):
    return datetime.fromisoformat(valor).strftime("%d/%m/%Y")


@app.context_processor
def contexto():
    return dict(estados=ESTADOS, hoy=datetime.now(timezone.utc).date().isoformat())


def areas_activas():
    return dict(g.db.execute("SELECT area_cod,area_nombre FROM area WHERE area_estado='Activo' ORDER BY area_cod"))


def alcance():
    if g.admin:
        return "1=1", []
    return "d.area_id=?", [g.usuario["area_id"]]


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
    with g.db:
        secuencia, codigo = registrar(asunto, nombre, tipo, area, dni, folios, numero, g.usuario)
    flash(f"Expediente {codigo} registrado.")
    return secuencia


@app.route("/", methods=["GET", "POST"])
def index():
    areas = areas_activas()
    tipos = dict(g.db.execute("""
        SELECT tipodocumento_id,tipodo_descripcion FROM tipo_documento
        JOIN tipo_documento_plazo USING(tipodocumento_id)
        WHERE tipodo_estado='Activo' AND dias_habiles>0 ORDER BY tipodocumento_id
    """))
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
    resumen = dict(g.db.execute(f"""
        SELECT doc_estatus,count(*) FROM documento d WHERE {where} GROUP BY doc_estatus
    """, params))
    total = sum(resumen.values())
    if q:
        where += """ AND instr(normalizar(d.documento_id || ' ' || d.doc_asunto || ' ' ||
                    d.doc_nombreremitente || ' ' || coalesce(d.doc_nrodocumento,'') || ' ' ||
                    t.tipodo_descripcion || ' ' || a.area_nombre), ?) > 0"""
        params.append(normalizar(q))
    if estado:
        where += " AND d.doc_estatus=?"
        params.append(estado)
    if area is not None:
        if area not in areas:
            abort(400)
        where += " AND d.area_id=?"
        params.append(area)
    consulta = f"""
        FROM documento d JOIN area a ON d.area_id=a.area_cod
        JOIN tipo_documento t USING(tipodocumento_id)
        LEFT JOIN tipo_documento_plazo p USING(tipodocumento_id)
        WHERE {where}
    """
    cantidad = g.db.execute("SELECT count(*) " + consulta, params).fetchone()[0]
    paginas = max(1, (cantidad + POR_PAGINA - 1) // POR_PAGINA)
    pagina = min(max(1, pagina), paginas)
    filas = g.db.execute("""
        SELECT d.doc_correlativo,d.documento_id,d.doc_asunto,d.doc_nombreremitente,d.doc_estatus,
               a.area_nombre,t.tipodo_descripcion,d.doc_fecharegistro,
               CASE WHEN p.dias_habiles>0 THEN plazo(d.doc_fecharegistro,p.dias_habiles) END AS vence
        """ + consulta + " ORDER BY d.doc_correlativo DESC LIMIT ? OFFSET ?",
        [*params, POR_PAGINA, (pagina-1)*POR_PAGINA]).fetchall()
    return render_template("index.html", filas=filas, total=total, resumen=resumen, q=q,
                           estado=estado, area=area, pagina=pagina, paginas=paginas, cantidad=cantidad,
                           areas=areas, tipos=tipos, error=error), 400 if error else 200


@app.route("/<int:id>/expediente", methods=["GET", "POST"])
def expediente(id):
    if not 1 <= id <= 99999999:
        abort(404)
    where, params = alcance()
    doc = g.db.execute(f"""
        SELECT d.*,a.area_nombre,t.tipodo_descripcion,
               CASE WHEN p.dias_habiles>0 THEN plazo(d.doc_fecharegistro,p.dias_habiles) END AS vence
        FROM documento d JOIN area a ON d.area_id=a.area_cod
        JOIN tipo_documento t USING(tipodocumento_id)
        LEFT JOIN tipo_documento_plazo p USING(tipodocumento_id)
        WHERE {where} AND doc_correlativo=?
    """, [*params, id]).fetchone()
    if not doc:
        abort(404)
    historial = g.db.execute("""
        SELECT m.*,o.area_nombre AS origen,a.area_nombre AS destino,u.usu_usuario
        FROM movimiento m LEFT JOIN area o ON o.area_cod=m.area_origen_id
        LEFT JOIN area a ON a.area_cod=m.areadestino_id LEFT JOIN usuario u ON u.usu_id=m.usuario_id
        WHERE documento_id=? ORDER BY movimiento_id DESC
    """, (doc["documento_id"],)).fetchall()
    areas = areas_activas()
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
        if accion not in ("derivar", "cerrar"):
            error = "Selecciona una acción válida."
        elif not 1 <= len(nota) <= 255:
            error = "Escribe una nota o respuesta de hasta 255 caracteres."
        elif not cerrar and (destino not in areas or destino == origen):
            error = "Selecciona otra área para derivar."
        else:
            with g.db:
                mover(doc["documento_id"], origen, destino, "Atendido" if cerrar else "En trámite", nota, g.usuario)
            flash("Expediente atendido." if cerrar else f"Expediente derivado a {areas[destino]}.")
            if not g.admin and not cerrar:
                return redirect(url_for("index"))
            return redirect(url_for("expediente", id=id))
    return render_template("expediente.html", doc=doc, historial=historial,
                           areas=areas, error=error), 400 if error else 200


if __name__ == "__main__":
    init()
    app.run(host="127.0.0.1", port=5000)
