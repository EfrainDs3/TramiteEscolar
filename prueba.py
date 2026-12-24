"""Ejecutar con python prueba.py. Usa exclusivamente bases temporales."""
import sqlite3
import unittest
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from app import app, init
from datos import plazo


class Tramites(unittest.TestCase):
    def setUp(self):
        carpeta = TemporaryDirectory()
        self.addCleanup(carpeta.cleanup)
        self.ruta = Path(carpeta.name) / "prueba.db"
        config = patch.dict(app.config, TESTING=True, DB=self.ruta)
        config.start()
        self.addCleanup(config.stop)
        init()
        self.db = sqlite3.connect(self.ruta)
        self.addCleanup(self.db.close)
        self.admin = app.test_client()
        self.admin.get("/ingresar")
        self.cuenta = dict(usuario="local", clave="Ejemplo-local-123", confirmacion="Ejemplo-local-123")
        self.datos = dict(area=2, nombre="Remitente", dni="00000001", folios=2,
                          numero="A-2026", texto="Prueba escolar", tipo=1)

    def post(self, cliente, url, **datos):
        with cliente.session_transaction() as sesion:
            token = sesion["token"]
        return cliente.post(url, data=dict(token=token, **datos))

    def configurar(self):
        respuesta = self.post(self.admin, "/ingresar", accion="configurar", **self.cuenta)
        self.assertEqual(respuesta.status_code, 302)
        self.assertEqual(respuesta.location, "/")

    def operador(self, nombre, area):
        cuenta = dict(self.cuenta, usuario=nombre)
        self.assertEqual(self.post(self.admin, "/usuarios", accion="crear", area=area, **cuenta).status_code, 302)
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
        self.assertEqual(self.db.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_creacion_atomica(self):
        app.config["DB"] = self.ruta.with_name("otra.db")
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
        self.assertFalse(self.db.execute("PRAGMA foreign_key_check").fetchall())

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
        self.db.execute("""CREATE TRIGGER fallo BEFORE INSERT ON auditoria
                           BEGIN SELECT RAISE(ABORT, 'Fallo simulado'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            self.post(self.admin, url, version=anterior, accion="cerrar", texto="Respuesta")
        self.assertEqual(self.version(), anterior)
        self.assertEqual(self.valor("SELECT doc_estatus FROM documento WHERE doc_correlativo=7"), "Pendiente")

    def test_plazos(self):
        self.assertEqual(plazo("2026-12-18", 1), date(2026, 12, 21))
        self.assertEqual(plazo("2026-12-19", 5), date(2026, 12, 25))
        self.assertEqual(plazo("2026-12-20", 7), date(2026, 12, 29))


if __name__ == "__main__":
    unittest.main(verbosity=2)
