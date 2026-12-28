"""Pipeline de impresión por línea de comandos para la Elegoo Centauri Carbon 2.

Uso:
  py imprimir.py modelo.(scad|stl|3mf|obj|step) [--filamento PLA] [--capa 0.20]
                 [--relleno 15] [--soportes | --soportes-pintados] [--paredes N] [--brim] [--no-orientar] [--copias N] [--velocidad 75]
                 [--enviar] [--sin-iniciar]

Sin --enviar solo lamina y muestra el resumen (tiempo, filamento con purga).
Con --enviar sube el G-code a la impresora y arranca la impresión
(salvo que se use --sin-iniciar). La IP y el código se leen de config.json.
"""
import argparse
import math
import subprocess
import shutil
import sys
from pathlib import Path

import asyncio

from taller3d import config, seguridad, slicer

CENTAURI = Path(shutil.which("centauri") or Path(sys.executable).parent / "Scripts" / "centauri.exe")
DENSIDADES = {"PLA": 1.24, "PETG": 1.27, "ABS": 1.04, "ASA": 1.07, "TPU": 1.21, "PC": 1.20}


def _conectar(cfg: dict):
    from pycentauri import CC2Printer
    return CC2Printer.connect(cfg["host"], access_code=cfg["access_code"], enable_control=True)


def filamento_disponible(cfg: dict) -> tuple[bool, str]:
    async def leer():
        async with await _conectar(cfg) as p:
            return await seguridad.filamento_disponible(p)
    return asyncio.run(leer())


def vigilar(cfg: dict) -> str:
    async def correr():
        async with await _conectar(cfg) as p:
            return await seguridad.vigilar_carga(p)
    return asyncio.run(correr())


def _ajustes(args) -> dict | None:
    aj = {}
    if args.paredes:
        aj["wall_loops"] = str(args.paredes)
    if args.soportes_pintados:
        aj.update(enable_support="1", support_type="tree(manual)")
    return aj or None


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("modelo")
    ap.add_argument("--filamento", default="PLA",
                    help="perfil; multicolor: uno por color separados por coma (T1,T2,...)")
    ap.add_argument("--colores", help="multicolor: colores reales #hex separados por coma (para la purga)")
    ap.add_argument("--purga", choices=["normal", "ahorro"], default="normal",
                    help="normal = como ElegooSlicer; ahorro = ~50 %% menos purga (taller3d/purga.py)")
    ap.add_argument("--capa", type=float)
    ap.add_argument("--relleno", type=int)
    ap.add_argument("--soportes", action="store_true")
    ap.add_argument("--soportes-pintados", action="store_true",
                    help="solo los soportes que pintó el autor en el 3MF (tree manual)")
    ap.add_argument("--brim", action="store_true")
    ap.add_argument("--paredes", type=int, help="cantidad de paredes (perímetros)")
    ap.add_argument("--no-orientar", action="store_true")
    ap.add_argument("--no-acomodar", action="store_true",
                    help="respetar la posición X/Y del modelo (juegos que ocupan toda la cama)")
    ap.add_argument("--copias", type=int, default=1)
    ap.add_argument("--velocidad", type=int, help="%% de velocidad del perfil (por defecto config.VELOCIDAD_PCT)")
    ap.add_argument("--enviar", action="store_true")
    ap.add_argument("--sin-iniciar", action="store_true")
    args = ap.parse_args()

    modelo = Path(args.modelo).resolve()
    if not modelo.exists():
        sys.exit(f"No existe {modelo}")

    print(f"Laminando {modelo.name} (filamento {args.filamento})...")
    try:
        fils = [x.strip() for x in args.filamento.split(",")]
        gcode = slicer.laminar(modelo, filamento=fils if len(fils) > 1 else fils[0], capa=args.capa,
                               colores=args.colores.split(",") if args.colores else None,
                               purga_modo=args.purga,
                               relleno=args.relleno, soportes=args.soportes, brim=args.brim,
                               orientar=not args.no_orientar, copias=args.copias, acomodar=not args.no_acomodar,
                               velocidad=args.velocidad,
                               ajustes_proceso=_ajustes(args))
    except slicer.SlicerError as e:
        sys.exit(str(e))
    a = slicer.analizar_gcode(gcode)
    dens = next((d for k, d in DENSIDADES.items() if k in args.filamento.upper()), 1.24)
    area = math.pi * (slicer.DIAMETRO_MM / 2) ** 2 / 1000
    print("\n=== Resumen ===")
    print(f"G-code:    {gcode}")
    print(f"Tiempo:    {a.tiempo_txt or '?'}")
    for f in a.filamentos:
        g_mod, g_pur = f.modelo_mm * area * dens, f.purga_mm * area * dens
        print(f"Filamento: T{f.indice + 1} {f.tipo}: {f.total_mm / 1000:.2f} m  "
              f"~{g_mod + g_pur:.1f} g (modelo {g_mod:.1f} g + purga {g_pur:.1f} g)")
    if a.capas:
        print(f"Capas:     {a.capas}")

    if not args.enviar:
        print("\n(No se envió a la impresora: usar --enviar)")
        return
    cfg = config.printer_config()
    if not cfg.get("host"):
        sys.exit("Falta config.json con 'host' y 'access_code'.")
    print(f"\nSubiendo a la impresora {cfg['host']}...")
    cmd = [str(CENTAURI), "upload", str(gcode), "--host", cfg["host"],
           "--access-code", cfg["access_code"], "--enable-control"]
    if not args.sin_iniciar:
        cmd.append("--start")
    subprocess.run(cmd, check=True)
    if args.sin_iniciar:
        print("Listo: archivo subido (sin iniciar).")
        return
    print("Impresión iniciada. Vigilando que el filamento llegue al cabezal...")
    res = vigilar(cfg)
    print({"ok": "Filamento en el cabezal: imprimiendo normalmente.",
           "detenida": "SE DETUVO: empezó a imprimir sin filamento en el cabezal.",
           "terminada": "La impresión terminó o se detuvo durante el arranque.",
           "tiempo": "No empezó a imprimir en 10 minutos; revisá la impresora."}[res])


if __name__ == "__main__":
    main()
