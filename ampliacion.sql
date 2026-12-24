-- Se aplica también a las instalaciones existentes, después de importar SQLite.
ALTER TABLE alumnos ADD COLUMN IF NOT EXISTS activo boolean NOT NULL DEFAULT true;
ALTER TABLE alumnos ADD COLUMN IF NOT EXISTS version integer NOT NULL DEFAULT 1;
ALTER TABLE documento_interno ADD COLUMN IF NOT EXISTS pdf bytea;
ALTER TABLE documento_interno ADD COLUMN IF NOT EXISTS solicitud uuid UNIQUE;

CREATE TABLE IF NOT EXISTS adjunto (
    id integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    documento_id text NOT NULL REFERENCES documento,
    usuario_id integer NOT NULL REFERENCES usuario,
    nombre text NOT NULL,
    contenido bytea NOT NULL CHECK (octet_length(contenido) BETWEEN 1 AND 5242880),
    creado timestamp NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS adjuntos_documento ON adjunto(documento_id);
CREATE INDEX IF NOT EXISTS expediente_alumno ON documento(alumno_id);
CREATE INDEX IF NOT EXISTS interno_area ON documento_interno_destino(area_id, interno_id);
CREATE INDEX IF NOT EXISTS interno_expediente ON documento_interno_destino(documento_id);
