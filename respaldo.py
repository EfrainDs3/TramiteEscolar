"""Genera una copia binaria de PostgreSQL sin pasarla por la consola."""
import subprocess
from datetime import datetime, timezone
from pathlib import Path

RAIZ = Path(__file__).resolve().parent
DOCKER = ["docker", "compose", "exec", "-T", "db"]


def respaldar():
    carpeta = RAIZ / "backups"
    carpeta.mkdir(mode=0o700, exist_ok=True)
    fecha = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    destino = carpeta / f"tramites-{fecha}.dump"
    parcial = destino.with_suffix(".parcial")
    with parcial.open("xb") as salida:
        subprocess.run([*DOCKER, "pg_dump", "-U", "postgres", "-Fc", "-n", "escolar", "tramites"],
                       cwd=RAIZ, stdout=salida, check=True)
    with parcial.open("rb") as entrada:
        indice = subprocess.run([*DOCKER, "pg_restore", "--list"], cwd=RAIZ, stdin=entrada,
                                stdout=subprocess.PIPE, check=True).stdout
    if b"TABLE DATA escolar documento " not in indice:
        raise RuntimeError("El respaldo carece de la tabla de expedientes.")
    parcial.rename(destino)
    print(destino)


if __name__ == "__main__":
    respaldar()
