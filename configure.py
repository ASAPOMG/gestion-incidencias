"""Genera una configuración local para Docker Compose, sin reemplazar archivos."""
import os
from pathlib import Path
from secrets import token_urlsafe


def main():
    root = Path(__file__).resolve().parent
    config = (root / ".env.example").read_text(encoding="utf-8")
    for name in ("DJANGO_SECRET_KEY", "POSTGRES_PASSWORD"):
        config = config.replace(f"{name}=\n", f"{name}={token_urlsafe(48)}\n")
    try:
        fd = os.open(root / ".env", os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        raise SystemExit("Ya existe .env. Se conserva la configuración actual.") from None
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(config)
    print("Configuración local creada. Conserva .env en privado.")


if __name__ == "__main__":
    main()
