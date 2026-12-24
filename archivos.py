"""Adjuntos privados y generación de copias de documentos internos."""
from io import BytesIO
from xml.sax.saxutils import escape

from flask import abort, g, request, send_file
from pypdf import PdfReader
from pypdf.errors import PdfReadError
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer
from werkzeug.utils import secure_filename

from datos import auditar

LIMITE_PDF = 5 * 1024 * 1024


def recibir_pdf():
    archivos = request.files.getlist("pdf")
    if len(archivos) > 1:
        raise ValueError("Selecciona un solo PDF por envío.")
    if not archivos or not archivos[0].filename:
        return None
    archivo = archivos[0]
    contenido = archivo.read(LIMITE_PDF + 1)
    if len(contenido) > LIMITE_PDF:
        abort(413, "El archivo PDF supera el límite de 5 MB.")
    if not archivo.filename.lower().endswith(".pdf") or not contenido.startswith(b"%PDF-"):
        raise ValueError("Selecciona un archivo PDF válido.")
    try:
        lector = PdfReader(BytesIO(contenido), strict=True)
        if lector.is_encrypted or not lector.pages:
            raise PdfReadError("Sin páginas accesibles")
        catalogo = lector.root_object
        nombres = catalogo.get("/Names", {})
        if hasattr(nombres, "get_object"):
            nombres = nombres.get_object()
        if ("/OpenAction" in catalogo or "/AA" in catalogo or
                "/JavaScript" in nombres or "/EmbeddedFiles" in nombres):
            raise PdfReadError("Contenido activo")
    except (PdfReadError, ValueError, KeyError, TypeError, IndexError, RecursionError, OSError, OverflowError) as exc:
        raise ValueError("Usa un PDF legible, sin contraseña, archivos incrustados ni acciones automáticas.") from exc
    nombre = secure_filename(archivo.filename[:-4])[:110] or "adjunto"
    return nombre + ".pdf", contenido


def guardar_pdf(codigo, archivo):
    nombre, contenido = archivo
    g.db.execute("""INSERT INTO adjunto(documento_id,usuario_id,nombre,contenido)
                    VALUES (%s,%s,%s,%s)""", (codigo, g.usuario["usu_id"], nombre, contenido))
    auditar(g.usuario, "PDF adjuntado", nombre, codigo)


def descargar(nombre, contenido):
    return send_file(BytesIO(contenido), mimetype="application/pdf", as_attachment=True,
                     download_name=nombre, conditional=False)


def generar_pdf(doc):
    buffer = BytesIO()
    pagina = SimpleDocTemplate(buffer, pagesize=A4, topMargin=100, bottomMargin=72,
                               leftMargin=60, rightMargin=60, title=doc["codigo"], author=doc["autor"])
    tinta = colors.HexColor("#102f44")
    verde = colors.HexColor("#00745f")
    texto = ParagraphStyle("texto", fontName="Helvetica", fontSize=11, leading=17, textColor=tinta)
    titulo = ParagraphStyle("titulo", parent=texto, fontName="Helvetica-Bold", fontSize=17, leading=22)
    meta = ParagraphStyle("meta", parent=texto, fontSize=10, leading=16)

    def marco(lienzo, documento):
        lienzo.setFillColor(tinta)
        lienzo.setFont("Helvetica-Bold", 14)
        lienzo.drawString(60, A4[1]-57, "I.E. Santa Rosa")
        lienzo.setFont("Helvetica", 10)
        lienzo.drawRightString(A4[0]-60, A4[1]-57, doc["codigo"])
        lienzo.setStrokeColor(verde)
        lienzo.line(60, A4[1]-70, A4[0]-60, A4[1]-70)
        lienzo.line(60, 53, A4[0]-60, 53)
        lienzo.drawString(60, 35, "Documento interno   /   " + doc["creado"].strftime("%d/%m/%Y"))
        lienzo.drawRightString(A4[0]-60, 35, f"Página {documento.page}")

    bloques = [Paragraph(escape(doc["tipo"]) + " " + escape(doc["codigo"]), titulo), Spacer(1, 18)]
    for etiqueta, valor in [("De", doc["origen"]), ("Para", doc["destino"]), ("Copia", doc["copias"]),
                            ("Emitido por", doc["autor"]), ("Asunto", doc["asunto"])]:
        if valor:
            bloques.append(Paragraph(f"<b>{etiqueta}</b> &nbsp; {escape(valor)}", meta))
    bloques.append(Spacer(1, 24))
    bloques.append(Paragraph(escape(doc["cuerpo"]).replace("\n", "<br/>"), texto))
    pagina.build(bloques, onFirstPage=marco, onLaterPages=marco)
    return buffer.getvalue(), pagina.page
