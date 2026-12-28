"""Rutas y configuración de la impresora."""
from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
DATA = BASE / "data"
GCODE_DIR = BASE / "gcode"
MODELOS_DIR = BASE / "modelos"
UPLOADS_DIR = MODELOS_DIR / "subidos"
DB_PATH = DATA / "taller3d.db"
LOG_PATH = DATA / "taller3d.log"
CONFIG_PATH = BASE / "config.json"


def printer_config() -> dict:
    """Lee config.json → {"host": ..., "access_code": ...}. Vacío si no existe."""
    if not CONFIG_PATH.exists():
        return {}
    return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))


def _ruta(clave: str, entorno: str, comandos: tuple[str, ...], fijas: dict[str, list[str]]) -> Path:
    """Ruta de un programa o carpeta: config.json "rutas" → variable de entorno → PATH → lugares típicos."""
    elegida = (printer_config().get("rutas") or {}).get(clave) or os.environ.get(entorno)
    if elegida:
        return Path(elegida)
    for c in comandos:
        if encontrado := shutil.which(c):
            return Path(encontrado)
    so = "win" if sys.platform.startswith("win") else "mac" if sys.platform == "darwin" else "linux"
    candidatos = [Path(os.path.expanduser(r)) for r in fijas.get(so, [])]
    return next((c for c in candidatos if c.exists()), candidatos[0] if candidatos else Path(clave))


PUERTO_APP = int(os.environ.get("TALLER3D_PUERTO") or printer_config().get("puerto") or 8790)

OPENSCAD = _ruta("openscad", "TALLER3D_OPENSCAD", ("openscad", "openscad-nightly"), {
    "win": [r"C:\Program Files\OpenSCAD (Nightly)\openscad.exe", r"C:\Program Files\OpenSCAD\openscad.exe"],
    "mac": ["/Applications/OpenSCAD.app/Contents/MacOS/OpenSCAD"],
    "linux": ["/usr/bin/openscad"]})
SLICER = _ruta("orcaslicer", "TALLER3D_ORCASLICER", ("orca-slicer", "orcaslicer"), {
    "win": [r"C:\Program Files\OrcaSlicer\orca-slicer.exe"],
    "mac": ["/Applications/OrcaSlicer.app/Contents/MacOS/OrcaSlicer"],
    "linux": ["/usr/bin/orca-slicer", "~/Applications/OrcaSlicer.AppImage"]})
# Perfiles CC2 de ElegooSlicer (JSON que el CLI de Orca sí lee; los de Orca vienen empaquetados).
PROFILES = _ruta("perfiles_elegoo", "TALLER3D_PERFILES", (), {
    "win": [r"C:\Program Files\ElegooSlicer\resources\profiles\Elegoo"],
    "mac": ["/Applications/ElegooSlicer.app/Contents/Resources/profiles/Elegoo"],
    "linux": ["~/.local/share/ElegooSlicer/resources/profiles/Elegoo", "/opt/ElegooSlicer/resources/profiles/Elegoo"]})
MACHINE_PROFILE = PROFILES / "machine/ECC2/Elegoo Centauri Carbon 2 0.4 nozzle.json"
PROCESS_PROFILE = PROFILES / "process/ECC2/0.20mm Standard @Elegoo CC2 0.4 nozzle.json"
FILAMENT_DIR = PROFILES / "filament/ECC2"

for _d in (DATA, GCODE_DIR, MODELOS_DIR, UPLOADS_DIR):
    _d.mkdir(parents=True, exist_ok=True)

# % de las velocidades del perfil Elegoo. 2026-11-27: a 100 % el rascador salió con huecos
# y bordes rasposos; la parte impresa en modo silencioso (50 %) salió impecable.
VELOCIDAD_PCT = 75

# Perfiles de filamento propios: un perfil de Elegoo + los valores calibrados.
# Hellbot PLA (2026-11-28, torre 230→190 con violeta pastel): <210 °C deja hilos; 215 limpio.
PERFILES_PROPIOS = {
    "Hellbot PLA": {
        "base": "Elegoo PLA @ECC2",
        "cambios": {"nozzle_temperature": ["215"], "nozzle_temperature_initial_layer": ["215"]},
    },
}
