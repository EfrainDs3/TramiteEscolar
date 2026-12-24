# Trámite documentario escolar

Aplicación local en Flask y SQLite para la institución ficticia I.E. Santa Rosa. Permite registrar expedientes, derivarlos entre áreas y cerrarlos con una respuesta. Usa solo información ficticia y un equipo de confianza.

## Inicio en Windows

Desde PowerShell, en la carpeta del proyecto, ejecuta estos comandos. Si ya existe el entorno `.venv` con sus dependencias, puedes empezar con las pruebas.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe prueba.py
.\.venv\Scripts\python.exe app.py
```

En Linux o macOS usa `python3 -m venv .venv` y sustituye `.\.venv\Scripts\python.exe` por `.venv/bin/python`. Se recomienda Python 3.12 o superior. Las pruebas usan bases temporales separadas.

1. Abre [la aplicación local](http://127.0.0.1:5000) en el mismo equipo. Usa un navegador con JavaScript habilitado.
2. La primera vez, crea la cuenta administradora. Elige un usuario de 3 a 40 caracteres y una contraseña de 12 a 128 caracteres. Guarda la contraseña. La aplicación todavía carece de recuperación de cuentas.
3. En **Usuarios**, crea operadores para las áreas que quieras probar. La cuenta histórica `demo` solo identifica los ejemplos.
4. En **Expedientes**, pulsa **Nuevo expediente**. Indica remitente, tipo, folios, asunto y área de destino. El DNI es opcional y debe tener ocho dígitos. El número admite hasta 15 caracteres.
5. Para comprobar el traspaso, entra con un operador en una ventana privada. Abre un expediente de su área, elige **Derivar a otra área**, escribe una nota y confirma. El expediente pasará a la bandeja de destino.
6. Para cerrar el trámite, selecciona **Marcar atendido**, registra la respuesta final y confirma. El cierre es definitivo.

Para detener el servidor usa Ctrl+C en la terminal. El puerto local es el 5000. Evita exponerlo a la red o conectarlo a un proxy, especialmente durante la configuración inicial.

## Permisos y seguimiento

| Operación | Administrador | Operador |
| --- | --- | --- |
| Ver bandeja e historial | Todas las áreas | Solo su área actual |
| Registrar expedientes | Sí | No |
| Derivar y cerrar | Cualquier expediente abierto | Expedientes abiertos de su área |
| Crear y desactivar operadores | Sí | No |

La desactivación impide el acceso desde la siguiente solicitud. La interfaz no reactiva cuentas. Los usuarios se guardan en minúsculas y las contraseñas se almacenan mediante la función de hash de Werkzeug. La sesión dura hasta ocho horas de inactividad. Al reiniciar, las sesiones se invalidan salvo que se configure una clave privada estable en la variable de entorno `TRAMITE_SECRET_KEY`.

Los indicadores cuentan todos los expedientes visibles para la cuenta. La búsqueda ignora mayúsculas y tildes y se combina con los filtros al pulsar **Buscar**. La tabla muestra hasta 12 resultados por página.

Cada alta, derivación o cierre actualiza el expediente, su historial y la auditoría en una sola transacción. Si otra persona cambió el expediente, vuelve a abrirlo antes de guardar. Un expediente que pasó a otra área desaparece de la bandeja del operador anterior.

## Datos y recuperación

- `modelo.sql` define 14 tablas. `datos.py` inicializa `demo.db` con seis ejemplos, cuatro áreas y cuatro tipos. Al reiniciar conserva los registros. El esquema se lee explícitamente en UTF-8.
- Los códigos combinan el año UTC y ocho dígitos de secuencia global. Las fechas y horas usan UTC. Los plazos cuentan de lunes a viernes desde el día siguiente al registro, sin descontar feriados. Son estimaciones de ejemplo.
- Si ya dispones de una base anterior, detén el servidor y conserva una copia de la base antes de actualizar. En una base compatible se mantienen los expedientes y se solicita crear el primer administrador.
- Si aparece **Esquema incompatible**, una versión anterior pudo haber leído mal las tildes al crear la base en Windows. Conserva el archivo original. Si solo contenía ejemplos, con el servidor detenido cambia el nombre de `demo.db` a uno disponible, por ejemplo `demo-anterior.db`, y vuelve a ejecutar `app.py`. Si contiene trámites que necesitas, revisa y migra una copia antes de continuar. La aplicación no elimina ni repara automáticamente bases incompatibles.

## Límites de esta versión

El servidor de desarrollo y los ejemplos están pensados para pruebas locales. Antes de trabajar con datos reales, valida permisos y plazos con la institución, establece la gestión y recuperación de cuentas, limita los intentos de acceso, define la protección y retención de datos y prueba copias de respaldo y restauración. Prepara un despliegue con HTTPS y un servidor de producción.

Quedan fuera de esta versión los adjuntos, la emisión interna con copias y la administración de alumnos, personal y catálogos desde la interfaz.
