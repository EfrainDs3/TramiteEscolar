"""Emisión y distribución de documentos internos."""
from uuid import UUID, uuid4

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from archivos import descargar, generar_pdf
from datos import auditar, pares, registrar

internos = Blueprint("internos", __name__, url_prefix="/internos")

# Las áreas de origen y copia mantienen acceso al documento emitido.
# La bandeja de expedientes mantiene sus propios permisos por área actual.
CONSULTA = """
    FROM documento_interno i
    JOIN area o ON o.area_cod=i.area_id
    JOIN tipo_documento t ON t.tipodocumento_id=i.tipodocumento_id
    JOIN usuario u ON u.usu_id=i.usuario_id
    JOIN documento_interno_destino p ON p.interno_id=i.id AND p.es_copia=0
    JOIN area a ON a.area_cod=p.area_id
    JOIN documento d ON d.documento_id=p.documento_id
    WHERE (%(admin)s OR i.area_id=%(area)s OR d.area_id=%(area)s OR EXISTS (
        SELECT 1 FROM documento_interno_destino c
        WHERE c.interno_id=i.id AND c.es_copia=1 AND c.area_id=%(area)s))
"""
CAMPOS = """SELECT i.id,i.codigo,i.creado,i.asunto,o.area_nombre AS origen,
                   a.area_nombre AS destino,t.tipodo_descripcion AS tipo,
                   u.usu_usuario AS autor,d.area_id AS actual,d.doc_correlativo """


def permisos():
    return {"admin": g.admin, "area": g.usuario["area_id"]}


@internos.get("")
def listado():
    q = request.args.get("q", "").strip()[:120]
    params = dict(permisos(), q=q)
    consulta = CONSULTA + """ AND strpos(normalizar(concat_ws(' ',i.codigo,i.asunto,o.area_nombre,
                                         a.area_nombre,t.tipodo_descripcion)),normalizar(%(q)s))>0"""
    total = g.db.execute("SELECT count(*) AS n " + consulta, params).fetchone()["n"]
    paginas = max(1, (total+19)//20)
    pagina = min(paginas, max(1, request.args.get("pagina", 1, type=int)))
    filas = g.db.execute(CAMPOS + consulta + " ORDER BY i.id DESC LIMIT 20 OFFSET %(offset)s",
                         dict(params, offset=(pagina-1)*20)).fetchall()
    return render_template("internos.html", filas=filas, q=q, total=total, paginas=paginas, pagina=pagina)


def emitir(areas, tipos):
    form = request.form
    destino = form.get("destino", type=int)
    tipo = form.get("tipo", type=int)
    asunto = form.get("asunto", "").strip()
    cuerpo = form.get("cuerpo", "").strip().replace("\r\n", "\n")
    try:
        copias = {int(v) for v in form.getlist("copias")}
        solicitud = UUID(form.get("solicitud", ""))
    except ValueError:
        abort(400)
    if tipo not in tipos or destino not in areas or not copias.issubset(areas):
        return "Selecciona un tipo y áreas de destino válidos."
    if destino in copias:
        return "El área destinataria ya recibe el original. Quítala de las copias."
    if not 1 <= len(asunto) <= 255 or not 1 <= len(cuerpo) <= 10000:
        return "Escribe el asunto y el contenido del documento."
    actor = g.usuario
    origen = actor["area_id"]
    g.db.execute("SELECT pg_advisory_xact_lock(310084)")
    previo = g.db.execute("SELECT id,usuario_id FROM documento_interno WHERE solicitud=%s",
                          (solicitud,)).fetchone()
    if previo:
        if previo["usuario_id"] != actor["usu_id"]:
            abort(409)
        return previo["id"]
    fila = g.db.execute("""SELECT CURRENT_TIMESTAMP AS fecha,coalesce(max(numero),0)+1 AS numero
                           FROM documento_interno WHERE area_id=%s AND tipodocumento_id=%s
                           AND anio=extract(year FROM CURRENT_DATE)""", (origen, tipo)).fetchone()
    anio = fila["fecha"].year
    codigo = f"INT-{anio}-{origen:02d}-{tipo:02d}-{fila['numero']:04d}"
    pdf, paginas = generar_pdf(dict(codigo=codigo, creado=fila["fecha"], autor=actor["usu_usuario"],
                                    tipo=tipos[tipo], origen=actor["area_nombre"], destino=areas[destino],
                                    copias=", ".join(areas[c] for c in sorted(copias)), asunto=asunto, cuerpo=cuerpo))
    interno = g.db.execute("""INSERT INTO documento_interno(area_id,sede_id,tipodocumento_id,anio,numero,
        codigo,asunto,cuerpo,usuario_id,pdf,solicitud) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
        (origen, actor["sede_id"], tipo, anio, fila["numero"], codigo, asunto, cuerpo,
         actor["usu_id"], pdf, solicitud)).fetchone()["id"]
    _, expediente = registrar(asunto, actor["area_nombre"], tipo, destino, "", paginas,
                              codigo, actor, interno=True)
    for area in [destino, *sorted(copias)]:
        copia = area != destino
        g.db.execute("""INSERT INTO documento_interno_destino(interno_id,documento_id,area_id,es_copia)
                        VALUES (%s,%s,%s,%s)""", (interno, None if copia else expediente, area, int(copia)))
    auditar(actor, "Documento emitido", codigo, expediente)
    g.db.commit()
    flash(f"Documento {codigo} emitido. Expediente {expediente}.")
    return interno


@internos.route("/nuevo", methods=["GET", "POST"])
def nuevo():
    if not g.edita:
        abort(403)
    areas = pares("""SELECT area_cod,area_nombre FROM area WHERE area_estado='Activo'
                     AND area_cod<>%s ORDER BY area_cod""", (g.usuario["area_id"],))
    tipos = pares("""SELECT tipodocumento_id,tipodo_descripcion FROM tipo_documento
                     JOIN tipo_documento_plazo USING(tipodocumento_id)
                     WHERE tipodo_estado='Activo' AND dias_habiles>0 ORDER BY tipodocumento_id""")
    error = None
    if request.method == "POST":
        resultado = emitir(areas, tipos)
        if isinstance(resultado, int):
            return redirect(url_for("internos.detalle", id=resultado))
        error = resultado
    return render_template("emitir.html", areas=areas, tipos=tipos, error=error,
                           solicitud=request.form.get("solicitud") or uuid4()), 400 if error else 200


@internos.get("/<int:id>")
def detalle(id):
    doc = g.db.execute(CAMPOS + ", i.cuerpo " + CONSULTA + " AND i.id=%(id)s",
                       dict(permisos(), id=id)).fetchone()
    if not doc:
        abort(404)
    copias = g.db.execute("""SELECT a.area_nombre FROM documento_interno_destino c
        JOIN area a ON a.area_cod=c.area_id WHERE c.interno_id=%s AND c.es_copia=1
        ORDER BY c.area_id""", (id,)).fetchall()
    return render_template("interno.html", doc=doc, copias=copias)


@internos.get("/<int:id>/pdf")
def pdf(id):
    doc = g.db.execute("SELECT i.codigo,i.pdf " + CONSULTA + " AND i.id=%(id)s",
                       dict(permisos(), id=id)).fetchone()
    if not doc or not doc["pdf"]:
        abort(404)
    return descargar(doc["codigo"] + ".pdf", doc["pdf"])
