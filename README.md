# Trámite documentario escolar

Aplicación local para la institución ficticia I.E. Santa Rosa. Flask se ejecuta en Windows y PostgreSQL 17 en Docker Desktop. Permite registrar expedientes, derivarlos entre áreas y cerrarlos con una respuesta. Usa solo información ficticia y un equipo de confianza.

## Inicio en Windows

Abre Docker Desktop con contenedores Linux. Necesitas Python 3.12 o superior y Docker Compose. En PowerShell, desde la carpeta del proyecto, ejecuta los siguientes comandos. Si ya tienes `.venv`, omite solo la primera línea.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe configurar.py
.\.venv\Scripts\python.exe prueba.py
.\.venv\Scripts\python.exe app.py
```

En Linux o macOS usa `python3 -m venv .venv` y sustituye `.\.venv\Scripts\python.exe` por `.venv/bin/python`. Las pruebas usan esquemas temporales de PostgreSQL con nombres aleatorios y los eliminan al terminar.

1. Abre [la aplicación local](http://127.0.0.1:5000) en el mismo equipo. Usa un navegador con JavaScript habilitado.
2. La primera vez, crea la cuenta administradora. Elige un usuario de 3 a 40 caracteres y una contraseña de 12 a 128 caracteres. Guarda la contraseña. La aplicación todavía carece de recuperación de cuentas.
3. En **Usuarios**, crea una cuenta de Operador o Consulta y elige su área. Usa **Editar permisos** para cambiar el rol o el área. La cuenta histórica `demo` solo identifica los ejemplos.
4. En **Expedientes**, pulsa **Nuevo expediente**. Indica remitente, tipo, folios, asunto y área de destino. El DNI es opcional y debe tener ocho dígitos. El número admite hasta 15 caracteres.
5. Para comprobar el traspaso, entra con un operador en una ventana privada. Abre un expediente de su área, elige **Derivar a otra área**, escribe una nota y confirma. El expediente pasará a la bandeja de destino.
6. Para cerrar el trámite, selecciona **Marcar atendido**, registra la respuesta final y confirma. El cierre es definitivo.

Para detener Flask usa Ctrl+C en la terminal. Para pausar la base usa `docker compose stop db`. Cuando quieras volver a usar el sistema, abre Docker Desktop y ejecuta `configurar.py` y `app.py` con el Python del entorno virtual. Evita exponerlo a la red o conectarlo a un proxy, especialmente durante la configuración inicial.

## Permisos y seguimiento

| Operación | Administrador | Operador | Consulta |
| --- | --- | --- | --- |
| Consultar expedientes y descargar sus PDF | Todas las áreas | Su área | Su área |
| Registrar expedientes externos y vincular alumnos | Sí | No | No |
| Adjuntar PDF, derivar y cerrar | Todos los abiertos | Abiertos de su área | No |
| Gestionar cuentas y alumnos | Sí | No | No |
| Emitir documentos internos | Sí | Sí | No |
| Consultar documentos internos | Todos | Enviados, actuales y copias de su área | Enviados, actuales y copias de su área |

El primer arranque muestra **Crear administrador**. Al salir se muestra **Iniciar sesión**. Hay un único administrador y los permisos de cada cuenta se consultan en cada solicitud.

La desactivación impide el acceso desde la siguiente solicitud. La interfaz no reactiva cuentas. Los usuarios se guardan en minúsculas y las contraseñas se almacenan mediante la función de hash de Werkzeug. La sesión dura hasta ocho horas de inactividad. Al reiniciar, las sesiones se invalidan salvo que se configure una clave privada estable en la variable de entorno `TRAMITE_SECRET_KEY`.

Los indicadores cuentan todos los expedientes visibles para la cuenta. La búsqueda ignora mayúsculas y tildes y se combina con los filtros al pulsar **Buscar**. La tabla muestra hasta 12 resultados por página.

Cada alta, derivación o cierre actualiza el expediente, su historial y la auditoría en una sola transacción. Si otra persona cambió el expediente, vuelve a abrirlo antes de guardar. Un expediente que pasó a otra área desaparece de la bandeja del operador anterior.

## Alumnos, archivos y emisión interna

- En **Alumnos** puedes buscar por DNI o nombre, registrar, editar, archivar y reactivar fichas. Un DNI identifica un solo alumno. Usa el campo **DNI del alumno vinculado** al crear un expediente. El remitente puede ser otra persona. Archivar conserva las referencias anteriores.
- Puedes cargar un PDF por envío al registrar el expediente o desde su ficha mientras siga abierto. El límite por archivo es de 5 MiB. Los adjuntos se guardan en PostgreSQL y se descargan desde la ficha con los permisos vigentes. La aplicación comprueba el formato y rechaza documentos cifrados. La validación no sustituye a un análisis antivirus.
- En **Internos**, elige **Emitir documento**. Indica el asunto, texto, área destinataria y las copias opcionales. Confirma para guardar el PDF definitivo con número por año, área de origen y tipo. Se crea un expediente para el destinatario. Las áreas en copia y la emisora conservan acceso al documento emitido. Los movimientos y adjuntos del expediente se rigen por el área actual. La emisión es interna y carece de firma digital.

## PostgreSQL en Docker

- `configurar.py` genera dos claves aleatorias en `.secrets/` durante la instalación y ejecuta `docker compose up -d --wait db`. Los siguientes arranques reutilizan las claves. Conserva una copia privada de esa carpeta. Cambiar los archivos de clave no cambia las contraseñas de una base ya inicializada.
- `compose.yaml` usa la imagen `postgres:17-bookworm` y publica el puerto solo en `127.0.0.1:55432`. El volumen persistente es `tramiteescolar_datos`. Evita `docker compose down -v` porque elimina los datos.
- `docker-init.sql` prepara la cuenta y el esquema `escolar` en la base `tramites` al crear el volumen. Flask usa esa cuenta sin privilegios de superusuario. El rol puede crear esquemas en esta base para ejecutar las pruebas.
- `docker compose ps` muestra el estado de la base y `docker compose logs --tail 50 db` permite diagnosticar el arranque. Si PostgreSQL no está disponible, la aplicación requiere recuperar la conexión para funcionar.

## Primera carga y migración

Detén la versión anterior antes de iniciar la nueva. En el primer arranque sobre un esquema vacío, `app.py` crea las 14 tablas de `modelo.sql`. Si hay un archivo `demo.db` junto a la aplicación, `migrar.py` lo abre en modo de solo lectura, comprueba su integridad y copia todos los datos en una sola transacción. Reajusta las secuencias para continuar la numeración. Si la importación falla, la transacción se revierte. Si no hay archivo anterior, se cargan seis ejemplos.

La aplicación ejecuta `ampliacion.sql` de forma idempotente al iniciar. Añade el estado y la versión de las fichas de alumnos, los campos de emisión y la tabla de adjuntos. Los siguientes arranques reutilizan PostgreSQL. El archivo SQLite queda como copia histórica y no recibe nuevos cambios. Conservarlo no sustituye a un respaldo actualizado del volumen.

Los códigos combinan el año UTC y ocho dígitos de secuencia global. Puede haber saltos si una operación se revierte. Las fechas y horas usan UTC. Los plazos de ejemplo cuentan de lunes a viernes desde el día siguiente al registro, sin descontar feriados.

## Copia de los datos

Con la base activa, ejecuta `.\.venv\Scripts\python.exe respaldo.py`. El archivo `.dump` se guarda en `backups/`, fuera de Git. El script verifica que PostgreSQL pueda leer el índice del respaldo. Para ensayar una restauración usa una base vacía independiente y la herramienta `pg_restore` de PostgreSQL 17. Protege estos archivos porque contienen las cuentas, expedientes y notas.

## Límites de esta versión

El servidor de desarrollo y los ejemplos están pensados para pruebas locales. Antes de trabajar con datos reales, valida permisos y plazos con la institución, establece la gestión y recuperación de cuentas, limita los intentos de acceso, define la protección y retención de datos y prueba copias de respaldo y restauración. Prepara un despliegue con HTTPS y un servidor de producción.

La gestión del personal y la edición de catálogos siguen pendientes.
