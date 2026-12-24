"""Sesiones locales y cuentas de la institución."""
import re
import secrets

from flask import Blueprint, abort, flash, g, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from datos import conectar, pares

acceso = Blueprint("acceso", __name__)


def hay_admin():
    return g.db.execute("SELECT 1 FROM usuario WHERE usu_rol='Administrador' LIMIT 1").fetchone()


@acceso.before_app_request
def identificar():
    if request.endpoint == "static" or request.endpoint is None:
        return
    if any("\x00" in valor for _, valor in request.values.items(multi=True)):
        abort(400)
    db = conectar()
    if request.method == "POST":
        if not session.get("token") or request.form.get("token") != session["token"]:
            abort(403, "La sesión del formulario venció. Actualiza la página e inténtalo de nuevo.")
        if request.endpoint in ("acceso.entrar", "acceso.usuarios"):
            # Serializa altas para que solo exista un administrador inicial.
            db.execute("SELECT pg_advisory_xact_lock(310083)")
    else:
        db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
    session.setdefault("token", secrets.token_hex(24))
    bloqueo = "FOR SHARE OF u" if request.method == "POST" else ""
    g.usuario = db.execute(f"""
        SELECT u.usu_id, u.usu_usuario, u.usu_rol, u.area_id, u.sede_id, a.area_nombre
        FROM usuario u JOIN area a ON a.area_cod=u.area_id
        WHERE u.usu_id=%s AND u.usu_estatus='Activo' AND a.area_estado='Activo'
          AND u.usu_rol IN ('Administrador','Operador','Consulta') {bloqueo}
    """, (session.get("uid"),)).fetchone()
    g.admin = bool(g.usuario and g.usuario["usu_rol"] == "Administrador")
    g.edita = bool(g.usuario and g.usuario["usu_rol"] in ("Administrador", "Operador"))
    if not g.usuario and request.endpoint != "acceso.entrar":
        return redirect(url_for("acceso.entrar"))
    if (g.usuario and not g.edita and request.method == "POST"
            and request.endpoint not in ("acceso.salir", "acceso.entrar")):
        abort(403, "Tu cuenta de consulta solo permite leer documentos.")


def crear_cuenta(rol, area):
    nombre = request.form.get("usuario", "").strip().lower()
    clave = request.form.get("clave", "")
    if not re.fullmatch(r"[a-z0-9._-]{3,40}", nombre):
        return "Usa de 3 a 40 letras sin tildes, números, puntos, guiones o guiones bajos."
    if len(clave.strip()) < 12 or len(clave) > 128:
        return "La contraseña debe tener entre 12 y 128 caracteres."
    if clave != request.form.get("confirmacion"):
        return "Las contraseñas no coinciden."
    if g.db.execute("SELECT 1 FROM usuario WHERE lower(usu_usuario)=%s", (nombre,)).fetchone():
        return "Ese nombre de usuario ya está registrado."
    g.db.execute("""INSERT INTO usuario(usu_usuario,usu_contra,area_id,sede_id,empresa_id,usu_rol,usu_estatus)
                    VALUES (%s,%s,%s,1,1,%s,'Activo')""", (nombre, generate_password_hash(clave), area, rol))


@acceso.route("/ingresar", methods=["GET", "POST"])
def entrar():
    if g.usuario:
        return redirect(url_for("index"))
    inicio = not hay_admin()
    if inicio and request.remote_addr not in ("127.0.0.1", "::1"):
        abort(403, "Crea la cuenta inicial desde el equipo donde se ejecuta la aplicación.")
    if request.method == "GET":
        return render_template("acceso.html", inicio=inicio)
    if inicio:
        if request.form.get("accion") != "configurar":
            abort(409)
        error = crear_cuenta("Administrador", 1)
        if error:
            return render_template("acceso.html", inicio=True, error=error), 400
        g.db.commit()
    elif request.form.get("accion") == "configurar":
        abort(409, "Ya se creó la cuenta inicial. Inicia sesión.")
    nombre = request.form.get("usuario", "").strip().lower()
    usuario = g.db.execute("""
        SELECT usu_id, usu_contra FROM usuario JOIN area ON area_cod=area_id
        WHERE usu_usuario=%s AND usu_estatus='Activo' AND area_estado='Activo'
          AND usu_rol IN ('Administrador','Operador','Consulta')
    """, (nombre,)).fetchone()
    if not usuario or not check_password_hash(usuario["usu_contra"], request.form.get("clave", "")):
        return render_template("acceso.html", inicio=False, error="Usuario o contraseña incorrectos."), 401
    session.clear()
    session.permanent = True
    session.update(uid=usuario["usu_id"], token=secrets.token_hex(24))
    return redirect(url_for("index"))


@acceso.post("/salir")
def salir():
    session.clear()
    return redirect(url_for("acceso.entrar"))


@acceso.route("/usuarios", methods=["GET", "POST"])
def usuarios():
    if not g.admin:
        abort(403)
    areas = pares("SELECT area_cod,area_nombre FROM area WHERE area_estado='Activo' ORDER BY area_cod")
    error = None
    if request.method == "POST":
        accion = request.form.get("accion")
        rol = request.form.get("rol", "Operador")
        area = request.form.get("area", type=int)
        if rol not in ("Operador", "Consulta"):
            abort(400)
        if accion == "desactivar":
            uid = request.form.get("id", type=int)
            if not uid or not 0 < uid < 2**63:
                abort(400)
            cambio = g.db.execute("""UPDATE usuario SET usu_estatus='Inactivo', usu_fecupdate=CURRENT_TIMESTAMP
                                     WHERE usu_id=%s AND usu_rol IN ('Operador','Consulta') AND usu_estatus='Activo'""", (uid,))
            if not cambio.rowcount:
                abort(409)
            flash("Cuenta desactivada.")
        elif accion == "editar":
            uid = request.form.get("id", type=int)
            if area not in areas or not uid or not 0 < uid < 2**31:
                abort(400)
            cambio = g.db.execute("""UPDATE usuario SET usu_rol=%s,area_id=%s,usu_fecupdate=CURRENT_TIMESTAMP
                                     WHERE usu_id=%s AND usu_rol IN ('Operador','Consulta')
                                     AND usu_estatus='Activo'""", (rol, area, uid))
            if not cambio.rowcount:
                abort(409)
            flash("Permisos actualizados.")
        elif accion == "crear":
            error = crear_cuenta(rol, area) if area in areas else "Elige un área activa."
            if not error:
                flash("Cuenta creada.")
        else:
            abort(400)
        if not error:
            g.db.commit()
            return redirect(url_for("acceso.usuarios"))
    cuentas = g.db.execute("""SELECT usu_id,usu_usuario,usu_rol,usu_estatus,area_id,area_nombre
                              FROM usuario JOIN area ON area_id=area_cod
                              WHERE usu_rol IN ('Administrador','Operador','Consulta') ORDER BY usu_id""").fetchall()
    return render_template("usuarios.html", cuentas=cuentas, areas=areas, error=error), 400 if error else 200
