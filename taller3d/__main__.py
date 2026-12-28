"""Arranca Taller 3D:  py -m taller3d [--abrir]"""
from __future__ import annotations

import logging
import socket
import sys
import urllib.request
import webbrowser
from logging.handlers import RotatingFileHandler

import uvicorn

from . import config

URL = f"http://127.0.0.1:{config.PUERTO_APP}/"


def _puerto_ocupado() -> bool:
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", config.PUERTO_APP)) == 0


def abrir_ventana() -> None:
    """Abre la app en una ventana propia de Edge (modo app); si no, en el navegador."""
    import shutil
    import subprocess
    from pathlib import Path

    candidatos = [shutil.which("msedge"),
                  r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
                  r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"]
    for exe in candidatos:
        if exe and Path(exe).exists():
            subprocess.Popen([exe, f"--app={URL}", "--window-size=1400,900"])
            return
    webbrowser.open(URL)


def _es_taller3d() -> bool:
    try:
        with urllib.request.urlopen(URL + "api/ajustes", timeout=2) as r:
            return "margen_pct" in r.read().decode("utf-8", "replace")
    except Exception:  # noqa: BLE001
        return False


def main() -> None:
    abrir = "--abrir" in sys.argv
    if _puerto_ocupado():
        if _es_taller3d():  # ya hay una instancia corriendo
            if abrir:
                abrir_ventana()
            return
        sys.exit(f"El puerto {config.PUERTO_APP} lo usa otro programa; "
                 "cambiá PUERTO_APP en taller3d/config.py")

    handler = RotatingFileHandler(config.LOG_PATH, maxBytes=1_000_000, backupCount=2,
                                  encoding="utf-8")
    logging.basicConfig(level=logging.INFO, handlers=[handler],
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    # httpx registra las URLs completas, que incluyen el código de acceso (?X-Token=).
    logging.getLogger("httpx").setLevel(logging.WARNING)
    # Con pythonw no hay consola: redirigir stdout/stderr para que uvicorn no falle.
    if sys.stdout is None or sys.stderr is None:
        # Archivo aparte: si comparte el del RotatingFileHandler, Windows no deja renombrarlo al
        # rotar (PermissionError en cada línea) y el log crecía sin límite (llegó a 116 MB).
        log_fh = open(config.DATA / "taller3d_consola.log", "w", encoding="utf-8", buffering=1)  # noqa: SIM115
        sys.stdout = sys.stdout or log_fh
        sys.stderr = sys.stderr or log_fh

    if abrir:
        import threading
        threading.Timer(2.0, abrir_ventana).start()

    from .app import app
    uvicorn.run(app, host="0.0.0.0" if config.printer_config().get("lan") else "127.0.0.1", port=config.PUERTO_APP, log_config=None,
                access_log=False)


if __name__ == "__main__":
    main()
