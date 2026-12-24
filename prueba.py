"""Pruebas de integración en esquemas PostgreSQL efímeros."""
import sqlite3
from io import BytesIO

from pypdf import PdfReader
from reportlab.pdfgen.canvas import Canvas
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime
from unittest.mock import patch
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.rows import tuple_row

from app import app, init
from datos import TABLAS, abrir, plazo


class Tramites(unittest.TestCase):
    def nuevo_esquema(self):
        esquema = "prueba_" + uuid4().hex
        nombre = sql.Identifier(esquema)
        self.db.execute(sql.SQL("CREATE SCHEMA {}").format(nombre))
        self.addCleanup(self.db.execute, sql.SQL("DROP SCHEMA {} CASCADE").format(nombre))
        self.db.execute(sql.SQL("SET search_path TO {}").format(nombre))
        app.config["ESQUEMA"] = esquema

    def setUp(self):
        config = patch.dict(app.config, TESTING=True)
        config.start()
        self.addCleanup(config.stop)
        self.db = abrir(row_factory=tuple_row, autocommit=True)
        self.addCleanup(self.db.close)
        self.nuevo_esquema()
        init()
        self.admin = app.test_client()
        self.admin.get("/ingresar")
        self.cuenta = dict(usuario="local", clave="Ejemplo-local-123", confirmacion="Ejemplo-local-123")
        self.datos = dict(area=2, nombre="Remitente", dni="00000001", folios=2,
                          numero="A-2026", texto="Prueba escolar", tipo=1)

    def post(self, cliente, url, **datos):
        with cliente.session_transaction() as sesion:
            token = sesion["token"]
        respuesta = cliente.post(url, data=dict(token=token, **datos))
        respuesta.request.input_stream.close()
        return respuesta

    def configurar(self):
        respuesta = self.post(self.admin, "/ingresar", accion="configurar", **self.cuenta)
        self.assertEqual(respuesta.status_code, 302)
        self.assertEqual(respuesta.location, "/")

    def operador(self, nombre, area, rol="Operador"):
        cuenta = dict(self.cuenta, usuario=nombre)
        self.assertEqual(self.post(self.admin, "/usuarios", accion="crear", area=area, rol=rol,
                                   **cuenta).status_code, 302)
        cliente = app.test_client()
        cliente.get("/ingresar")
        self.assertEqual(self.post(cliente, "/ingresar", accion="ingresar", **cuenta).status_code, 302)
        return cliente

    def valor(self, consulta):
        return self.db.execute(consulta).fetchone()[0]

    def version(self):
        return self.valor("SELECT max(movimiento_id) FROM movimiento")

    def test_inicializacion_utf8_y_reinicio(self):
        init()
        self.assertEqual(self.valor("SELECT count(*) FROM documento"), 6)
        self.assertEqual(self.valor("SELECT count(*) FROM documento WHERE doc_estatus='En trámite'"), 2)
        self.assertEqual(self.valor("SELECT area_nombre FROM area WHERE area_cod=2"), "Dirección")
        with self.assertRaises(psycopg.errors.ForeignKeyViolation):
            self.db.execute("INSERT INTO movimiento(documento_id) VALUES ('no-existe')")

    def test_creacion_atomica(self):
        self.nuevo_esquema()
        with patch("datos.mover", side_effect=RuntimeError("fallo de prueba")):
            with self.assertRaises(RuntimeError):
                init()
        init()
        self.assertEqual(app.test_client().get("/ingresar").status_code, 200)

    def test_configuracion_y_sesion(self):
        self.assertEqual(self.admin.get("/").location, "/ingresar")
        self.assertEqual(self.admin.get("/1/expediente").location, "/ingresar")
        self.assertEqual(self.admin.post("/").status_code, 403)
        self.assertEqual(self.admin.get("/ingresar", environ_base={"REMOTE_ADDR": "192.0.2.5"}).status_code, 403)
        self.assertEqual(self.post(self.admin, "/ingresar", accion="configurar",
                                   **dict(self.cuenta, clave="corta")).status_code, 400)
        self.configurar()
        self.assertNotEqual(self.valor("SELECT usu_contra FROM usuario WHERE usu_usuario='local'"), self.cuenta["clave"])
        self.assertEqual(self.admin.get("/usuarios").status_code, 200)
        self.assertEqual(self.admin.post("/", data=dict(self.datos, token="invalido")).status_code, 403)
        self.assertEqual(self.post(self.admin, "/salir").status_code, 302)
        self.admin.get("/ingresar")
        self.assertEqual(self.post(self.admin, "/ingresar", accion="configurar", **self.cuenta).status_code, 409)
        self.assertEqual(self.post(self.admin, "/ingresar", usuario="demo", clave="").status_code, 401)
        self.assertEqual(self.post(self.admin, "/ingresar", usuario="local", clave="error").status_code, 401)
        self.assertEqual(self.post(self.admin, "/ingresar", **self.cuenta).status_code, 302)

    def test_validaciones_sin_inserciones(self):
        self.configurar()
        for cambio in [dict(dni="123"), dict(dni="abcdefgh"), dict(texto=" "), dict(nombre=""),
                       dict(area=99), dict(tipo=-1), dict(folios=0), dict(folios=10000), dict(numero="1"*16)]:
            with self.subTest(cambio=cambio):
                r = self.post(self.admin, "/", **dict(self.datos, **cambio))
                self.assertEqual(r.status_code, 400)
                self.assertIn(b"data-abrir", r.data)
        self.assertEqual(self.valor("SELECT count(*) FROM documento"), 6)
        self.assertEqual(self.admin.get("/9999999999999999999999/expediente").status_code, 404)

    def test_derivacion_cierre_y_auditoria(self):
        self.configurar()
        url = self.post(self.admin, "/", **self.datos).location
        self.assertEqual(url, "/7/expediente")
        self.assertIn(b"Prueba escolar", self.admin.get(url).data)
        cambio = dict(area=3, version=self.version(), accion="derivar", texto="Revisar")
        for dato in [dict(area=2), dict(accion="otra"), dict(texto=" "), dict(area=0)]:
            self.assertEqual(self.post(self.admin, url, **dict(cambio, **dato)).status_code, 400)
        self.assertEqual(self.post(self.admin, url, **cambio).status_code, 302)
        self.assertEqual(self.post(self.admin, url, **cambio).status_code, 409)
        cierre = dict(version=self.version(), accion="cerrar", texto="Listo")
        self.assertEqual(self.post(self.admin, url, **cierre).status_code, 302)
        cierre.update(version=self.version())
        self.assertEqual(self.post(self.admin, url, **cierre).status_code, 409)
        self.assertEqual(self.db.execute("SELECT doc_estatus,area_id FROM documento WHERE doc_correlativo=7").fetchone(),
                         ("Atendido", 3))
        self.assertEqual(self.valor("SELECT count(*) FROM auditoria WHERE usuario='local'"), 3)
        self.assertEqual(self.valor("SELECT count(*) FROM movimiento WHERE usuario_id=2"), 3)

    def test_permisos_y_desactivacion(self):
        self.configurar()
        direccion = self.operador("direccion", 2)
        secretaria = self.operador("secretaria", 3)
        url = self.post(self.admin, "/", **self.datos).location
        self.assertNotIn(b"Prueba escolar", secretaria.get("/").data)
        self.assertNotIn(b"Nuevo expediente", direccion.get("/").data)
        self.assertEqual(direccion.get("/usuarios").status_code, 403)
        self.assertEqual(self.post(direccion, "/", **self.datos).status_code, 403)
        self.assertEqual(secretaria.get(url).status_code, 404)
        datos = dict(accion="derivar", area=3, texto="Transferir", version=self.version())
        self.assertEqual(self.post(secretaria, url, **datos).status_code, 404)
        self.assertEqual(self.post(direccion, url, **datos).location, "/")
        self.assertEqual(direccion.get(url).status_code, 404)
        self.assertEqual(self.post(direccion, url, **datos).status_code, 404)
        self.assertIn(b"Transferir", secretaria.get(url).data)
        self.assertEqual(self.valor("SELECT usuario FROM auditoria ORDER BY id DESC LIMIT 1"), "direccion")
        uid = self.valor("SELECT usu_id FROM usuario WHERE usu_usuario='secretaria'")
        self.assertEqual(self.post(self.admin, "/usuarios", accion="desactivar", id=uid).status_code, 302)
        self.assertEqual(secretaria.get(url).location, "/ingresar")

    def test_filtros_y_paginacion(self):
        self.configurar()
        for _ in range(13):
            self.post(self.admin, "/", **dict(self.datos, texto="Revisión <b>final</b>"))
        ruta = "/?q=revision&estado=Pendiente&area=2"
        r = self.admin.get(ruta).data
        self.assertIn(b"13 expedientes", r)
        self.assertIn(b"&lt;b&gt;final&lt;/b&gt;", r)
        self.assertIn(b"pagina=2", r)
        self.assertIn(b"/7/expediente", self.admin.get(ruta + "&pagina=2").data)
        self.assertIn(b"Sin resultados", self.admin.get("/?q=revision&area=3").data)
        self.assertIn(b"Sin resultados", self.admin.get("/?q=%25").data)

    def test_fallo_de_auditoria_revierte_movimiento(self):
        self.configurar()
        url = self.post(self.admin, "/", **self.datos).location
        anterior = self.version()
        self.db.execute("""ALTER TABLE auditoria ADD CONSTRAINT fallo_simulado
                           CHECK (detalle <> 'Respuesta')""")
        with self.assertRaises(psycopg.errors.CheckViolation):
            self.post(self.admin, url, version=anterior, accion="cerrar", texto="Respuesta")
        self.assertEqual(self.version(), anterior)
        self.assertEqual(self.valor("SELECT doc_estatus FROM documento WHERE doc_correlativo=7"), "Pendiente")

    def test_registros_y_cierres_concurrentes(self):
        self.configurar()
        cookie = self.admin.get_cookie("session")

        def enviar(url, datos):
            cliente = app.test_client()
            cliente.set_cookie("session", cookie.value)
            return self.post(cliente, url, **datos)

        with ThreadPoolExecutor(max_workers=4) as pool:
            altas = list(pool.map(lambda _: enviar("/", self.datos), range(4)))
            self.assertEqual({r.location for r in altas}, {f"/{i}/expediente" for i in range(7, 11)})
            version = self.valor("""SELECT max(movimiento_id) FROM movimiento
                                    JOIN documento USING(documento_id) WHERE doc_correlativo=7""")
            datos = dict(accion="cerrar", texto="Revisado", version=version)
            cierres = list(pool.map(lambda _: enviar("/7/expediente", datos), range(2)))
            self.assertEqual(sorted(r.status_code for r in cierres), [302, 409])
            self.assertEqual(self.valor("SELECT count(*) FROM auditoria WHERE detalle='Revisado'"), 1)

    def test_migracion_unica_y_secuencias(self):
        self.configurar()
        with TemporaryDirectory() as carpeta:
            origen = Path(carpeta) / "anterior.db"
            with closing(sqlite3.connect(origen)) as anterior:
                for tabla in TABLAS:
                    # La versión anterior no tenía los campos añadidos por ampliacion.sql.
                    campos = {"alumnos": "id,dni,nombre,apellido_paterno,apellido_materno,celular,email,direccion",
                              "documento_interno": "id,area_id,sede_id,tipodocumento_id,anio,numero,codigo,asunto,cuerpo,archivo,usuario_id,creado"}
                    cursor = self.db.execute(sql.SQL("SELECT {} FROM {}").format(
                        sql.SQL(campos.get(tabla, "*")), sql.Identifier(tabla)))
                    nombres = [campo.name for campo in cursor.description]
                    anterior.execute(f"CREATE TABLE {tabla} ({','.join(nombres)})")
                    marcas = ",".join("?" for _ in nombres)
                    for fila in cursor:
                        valores = [str(v) if isinstance(v, date) else v for v in fila]
                        anterior.execute(f"INSERT INTO {tabla} VALUES ({marcas})", valores)
                anterior.commit()
            self.nuevo_esquema()
            init(origen)
            init(origen)
            self.assertEqual(self.valor("SELECT count(*) FROM auditoria"), 10)
            self.assertEqual(self.valor("SELECT count(*) FROM usuario"), 2)
            self.assertEqual(self.post(self.admin, "/", **self.datos).location, "/7/expediente")
            self.assertEqual(self.version(), 11)

    def test_rol_consulta_y_cambio_de_permisos(self):
        self.configurar()
        lector = self.operador("lectura", 2, "Consulta")
        url = self.post(self.admin, "/", **self.datos).location
        self.assertEqual(lector.get(url).status_code, 200)
        self.assertNotIn(b'id="movimiento"', lector.get(url).data)
        for ruta in ("/usuarios", "/alumnos", "/internos/nuevo"):
            self.assertEqual(lector.get(ruta).status_code, 403)
        for ruta in ("/", url, "/internos/nuevo", "/alumnos/nuevo", "/usuarios"):
            self.assertEqual(self.post(lector, ruta, **self.datos).status_code, 403)
        uid = self.valor("SELECT usu_id FROM usuario WHERE usu_usuario='lectura'")
        self.assertEqual(self.post(self.admin, "/usuarios", accion="editar", id=uid,
                                   rol="Administrador", area=2).status_code, 400)
        self.assertEqual(self.post(self.admin, "/usuarios", accion="editar", id=uid,
                                   rol="Operador", area=2).status_code, 302)
        self.assertIn(b'id="movimiento"', lector.get(url).data)
        self.assertEqual(self.post(lector, "/salir").status_code, 302)
        self.assertEqual(lector.get(url).location, "/ingresar")

    def test_padron_y_expediente(self):
        self.configurar()
        self.assertEqual(self.admin.get("/alumnos").status_code, 200)
        alta = dict(accion="guardar", nombre="Andrea", apellido_paterno="Pérez", dni="00234567")
        url = self.post(self.admin, "/alumnos/nuevo", **alta).location
        self.assertEqual(url, "/alumnos/1")
        self.assertEqual(self.post(self.admin, "/alumnos/nuevo", **alta).status_code, 400)
        self.assertIn(b"Andrea", self.admin.get("/alumnos?q=perez").data)
        alta.update(nombre="Ana")
        self.assertEqual(self.post(self.admin, url, version=1, **alta).status_code, 302)
        self.assertEqual(self.post(self.admin, url, version=1, **alta).status_code, 409)
        ficha = self.post(self.admin, "/", **self.datos, alumno_dni=alta["dni"]).location
        self.assertIn(b"Ana", self.admin.get(ficha).data)
        self.assertIn(b"Prueba escolar", self.admin.get(url).data)
        self.assertEqual(self.post(self.admin, url, accion="archivar", version=2).status_code, 302)
        self.assertEqual(self.post(self.admin, "/", **self.datos, alumno_dni=alta["dni"]).status_code, 400)
        self.assertIn(b"Ana", self.admin.get(ficha).data)
        self.assertEqual(self.post(self.admin, url, accion="reactivar", version=3).status_code, 302)
        self.assertEqual(self.valor("SELECT count(*) FROM documento"), 7)

    def test_adjunto_se_mueve_con_expediente(self):
        self.configurar()
        archivo = BytesIO()
        pdf = Canvas(archivo)
        pdf.drawString(50, 50, "Prueba de archivo")
        pdf.save()
        contenido = archivo.getvalue()
        url = self.post(self.admin, "/", **self.datos, pdf=(BytesIO(contenido), "../ficha.pdf")).location
        self.assertIn(b"ficha.pdf", self.admin.get(url).data)
        operador = self.operador("operador", 2)
        lector = self.operador("lector", 3, "Consulta")
        self.assertEqual(operador.get("/adjuntos/1").data, contenido)
        self.assertEqual(lector.get("/adjuntos/1").status_code, 404)
        self.assertEqual(app.test_client().get("/adjuntos/1").location, "/ingresar")
        self.assertEqual(self.post(operador, url, accion="adjuntar", version=self.version(),
                                   pdf=(BytesIO(contenido), "otro.pdf")).status_code, 302)
        self.post(operador, url, accion="derivar", version=self.version(), area=3, texto="Enviar")
        self.assertEqual(operador.get("/adjuntos/1").status_code, 404)
        self.assertEqual(lector.get("/adjuntos/2").data, contenido)
        self.assertIn("attachment", lector.get("/adjuntos/2").headers["Content-Disposition"])
        self.post(self.admin, url, accion="cerrar", version=self.version(), texto="Cerrado")
        self.assertEqual(self.post(self.admin, url, accion="adjuntar", version=self.version(),
                                   pdf=(BytesIO(contenido), "mas.pdf")).status_code, 409)

    def test_rechazo_archivo_invalido(self):
        self.configurar()
        for contenido, nombre, estado in [(b"texto", "falso.pdf", 400),
                                          (b"%PDF-1.7 roto", "falso.pdf", 400),
                                          (b"%PDF-1", "archivo.txt", 400),
                                          (bytes(5242881), "grande.pdf", 413)]:
            with self.subTest(nombre=nombre):
                respuesta = self.post(self.admin, "/", **self.datos, pdf=(BytesIO(contenido), nombre))
                self.assertEqual(respuesta.status_code, estado)
        self.assertEqual(self.valor("SELECT count(*) FROM documento"), 6)
        self.assertEqual(self.valor("SELECT count(*) FROM adjunto"), 0)

    def test_emision_y_copias(self):
        self.configurar()
        origen = self.operador("direccion", 2)
        destino = self.operador("secretaria", 3)
        copia = self.operador("coordinacion", 4, "Consulta")
        otro = self.operador("mesa", 1)
        datos = dict(solicitud=str(uuid4()), asunto="Informe anual", cuerpo="Asistencia y evaluación",
                     tipo=3, destino=3, copias=[4])
        self.assertEqual(origen.get("/internos/nuevo").status_code, 200)
        self.assertEqual(self.post(origen, "/internos/nuevo", **dict(datos, copias=[3])).status_code, 400)
        url = self.post(origen, "/internos/nuevo", **datos).location
        self.assertEqual(url, "/internos/1")
        self.assertEqual(self.post(origen, "/internos/nuevo", **datos).location, url)
        self.assertEqual(self.valor("SELECT count(*) FROM documento"), 7)
        self.assertEqual(self.valor("SELECT count(*) FROM documento_interno_destino"), 2)
        for cliente in (origen, destino, copia, self.admin):
            self.assertIn(b"Informe anual", cliente.get("/internos").data)
            self.assertIn(b"Informe anual", cliente.get(url).data)
            archivo = cliente.get(url + "/pdf")
            self.assertEqual(archivo.mimetype, "application/pdf")
            self.assertIn("Asistencia y evaluación", PdfReader(BytesIO(archivo.data)).pages[0].extract_text())
        self.assertEqual(otro.get(url).status_code, 404)
        self.assertEqual(otro.get(url + "/pdf").status_code, 404)
        self.assertEqual(copia.get("/7/expediente").status_code, 404)
        self.assertIn(b"/internos/1", destino.get("/7/expediente").data)

    def test_plazos(self):
        self.assertEqual(plazo(datetime(2026, 12, 18), 1), date(2026, 12, 21))
        self.assertEqual(plazo(datetime(2026, 12, 19), 5), date(2026, 12, 25))
        self.assertEqual(plazo(datetime(2026, 12, 20), 7), date(2026, 12, 29))


if __name__ == "__main__":
    unittest.main(verbosity=2)
