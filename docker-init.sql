-- Se ejecuta una sola vez en un volumen vacío.
DO $$
BEGIN
    EXECUTE format('CREATE ROLE escolar LOGIN PASSWORD %L',
                   trim(pg_read_file('/run/secrets/app_password')));
END
$$;
GRANT CREATE ON DATABASE tramites TO escolar;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
CREATE SCHEMA escolar AUTHORIZATION escolar;
