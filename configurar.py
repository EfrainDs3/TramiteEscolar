"""Prepara las claves locales y levanta solo la base de este proyecto."""
import secrets
import subprocess
from pathlib import Path


def iniciar_bd():
    raiz = Path(__file__).resolve().parent
    carpeta = raiz / ".secrets"
    carpeta.mkdir(mode=0o700, exist_ok=True)
    for nombre in ("postgres_password", "app_password"):
        ruta = carpeta / nombre
        if not ruta.exists():
            with ruta.open("x", encoding="ascii") as archivo:
                archivo.write(secrets.token_hex(32))
        if not ruta.read_text(encoding="ascii").strip():
            raise ValueError(f"La clave {nombre} está vacía.")
    subprocess.run(["docker", "compose", "up", "-d", "--wait", "db"], cwd=raiz, check=True)


if __name__ == "__main__":
    iniciar_bd()
