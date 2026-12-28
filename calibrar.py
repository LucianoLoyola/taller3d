"""Pruebas de calibración de filamento para la CC2.

Lamina el modelo con el perfil Elegoo PLA y modifica el G-code para que cada altura
use otro valor. Se lee mirando la pieza a qué altura sale mejor.

    py calibrar.py temperatura                        # torre de MakerWorld 230 → 190 °C
    py calibrar.py retraccion  [--temp 210]           # Easy Quick Retraction Test (MakerWorld)
    py calibrar.py pa          [--temp 210]           # pressure advance 0 → 0,08 (diseño propio)
    py calibrar.py flujo       [--temp 210]           # caudal máximo 5 → 30 mm³/s (diseño propio)
    py calibrar.py velocidad   [--modelo X] [--desde 50 --hasta 150 --paso 25]  # % de velocidad por tramo (M220)

Orden recomendado: temperatura → (fijar la temperatura) → retraccion → pa → flujo.
Los G-code quedan en gcode/calib_*.gcode (no se envían; subirlos sin arrancar).
"""
from __future__ import annotations

import argparse
import sys
import math
import re
from pathlib import Path

from taller3d import slicer

if hasattr(sys.stdout, "reconfigure"):  # la consola de Windows no siempre es UTF-8
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

REPO = Path(__file__).resolve().parent
DIR = REPO / "modelos" / "calibracion"
AREA_FIL = math.pi * (1.75 / 2) ** 2   # mm² del filamento
DENSIDAD_PLA = 1.24
VEL_MAX = 350   # mm/s, tope de seguridad en la prueba de caudal

# ----------------------------------------------------------------------- modelos

# Torre de PA: caja hueca de 2 paredes (sin relleno ni tapa). Marcas cada 5 mm en la cara frontal.
TORRE_PA = """cube([40, 40, 40]);
for (z = [5 : 5 : 35]) translate([17, -1, z]) cube([6, 1.01, 0.6]);
"""

# Caudal: cilindro en modo vaso (una sola pared en espiral).
FLUJO = """$fn = 120; cylinder(d = 80, h = 52);
"""


def _modelo(nombre: str, scad: str) -> Path:
    DIR.mkdir(parents=True, exist_ok=True)
    p = DIR / f"{nombre}.scad"
    p.write_text(scad, encoding="utf-8")
    return slicer.render_scad(p)


# ----------------------------------------------------------------------- G-code

def _externo(nombre: str, modelo: int, titulo: str) -> Path:
    """Modelo de MakerWorld que no se redistribuye: hay que bajarlo una vez a modelos/calibracion/."""
    stl = DIR / nombre
    if not stl.exists():
        sys.exit(f"Falta {stl}.\nBajá «{titulo}» de https://makerworld.com/models/{modelo} "
                 f"(STL) y guardalo con ese nombre.")
    return stl


def _z(linea: str) -> float | None:
    m = re.match(r";Z:([\d.]+)", linea)
    return float(m.group(1)) if m else None


def _por_capa(gcode: Path, valor_para, plantilla: str) -> None:
    """Inserta `plantilla.format(v)` al inicio de cada capa cuando cambia el valor."""
    out, actual = [], None
    for ln in gcode.read_text(encoding="utf-8").splitlines():
        out.append(ln)
        z = _z(ln)
        if z is not None:
            v = valor_para(z)
            if v != actual:
                out.append(plantilla.format(v) + " ; calibracion")
                actual = v
    gcode.write_text("\n".join(out) + "\n", encoding="utf-8")


def _num(ln: str, eje: str) -> float | None:
    m = re.search(rf"\b{eje}(-?[\d.]+)", ln.split(";")[0])
    return float(m.group(1)) if m else None


def _caudal(gcode: Path, flujo_para, desde_z: float) -> None:
    """Reescribe la velocidad de cada extrusión para que el caudal (mm³/s) siga flujo_para(z)."""
    out, z, x, y, f_orig, tocado = [], 0.0, None, None, None, False
    for ln in gcode.read_text(encoding="utf-8").splitlines():
        nz = _z(ln)
        if nz is not None:
            z = nz
        cod = ln.split(";")[0].rstrip()
        if re.match(r"G[01] ", cod):
            nx, ny, e, f = _num(cod, "X"), _num(cod, "Y"), _num(cod, "E"), _num(cod, "F")
            if f is not None:
                f_orig = f
            px, py = x, y
            x = nx if nx is not None else x
            y = ny if ny is not None else y
            if (z >= desde_z and e and e > 0 and (nx is not None or ny is not None)
                    and px is not None and py is not None):
                d = math.hypot(x - px, y - py)
                if d > 0.05:
                    seccion = e * AREA_FIL / d                              # mm² de la línea
                    nueva = min(flujo_para(z) / seccion, VEL_MAX) * 60      # mm/min
                    ln = re.sub(r"\s*F[\d.]+", "", cod) + f" F{nueva:.0f}"
                    tocado = True
            elif tocado and f is None and f_orig:
                ln = cod + f" F{f_orig:.0f}"                   # devolver la F modal original
            if f is not None:
                tocado = False
        out.append(ln)
    gcode.write_text("\n".join(out) + "\n", encoding="utf-8")


def _resumen(gcode: Path, titulo: str, lectura: list[str]) -> None:
    a = slicer.analizar_gcode(gcode)
    mm = sum(f.total_mm for f in a.filamentos)
    g = mm * AREA_FIL / 1000 * DENSIDAD_PLA
    print(f"\n=== {titulo} ===\nG-code: {gcode}\nTiempo: {a.tiempo_txt}   Filamento: ~{g:.0f} g   Capas: {a.capas}")
    for l in lectura:
        print("  " + l)


def _temp(t: int) -> dict:
    return {"nozzle_temperature": [str(t)], "nozzle_temperature_initial_layer": [str(t)]}


# ----------------------------------------------------------------------- pruebas

def temperatura(a) -> None:
    # Torre de MakerWorld (models/54325, 230→190 °C): base de 0,7 mm y bloques de 8 mm.
    # El 3MF no trae los cambios de temperatura (se cargan a mano en el slicer): los metemos acá.
    temps = list(range(230, 185, -5))
    stl = _externo("torre_temp_makerworld.stl", 54325, "Temperature Tower PLA 230-190")
    g = slicer.laminar(stl, filamento=a.filamento, nombre="calib_temperatura", orientar=False,
                       ajustes_filamento=_temp(temps[0]))
    _por_capa(g, lambda z: temps[min(len(temps) - 1, max(0, math.floor((z - 0.7 - 1e-6) / 8)))],
              "M104 S{}")
    _resumen(g, "Torre de temperatura", [
        f"Bloques de 8 mm, de abajo hacia arriba: {', '.join(f'{t} °C' for t in temps)} (grabado en cada uno).",
        "Elegí el bloque con mejor voladizo (izquierda), puente más recto (derecha),",
        "superficie más prolija y menos hilos. Ante la duda, el más frío de los buenos."])


def pa(a) -> None:
    stl = _modelo("torre_pa", TORRE_PA)
    g = slicer.laminar(stl, filamento=a.filamento, nombre="calib_pa", orientar=False, velocidad=100,
                       ajustes_proceso={"wall_loops": "2", "top_shell_layers": "0",
                                        "sparse_infill_density": "0%"},
                       ajustes_filamento=_temp(a.temp))
    _por_capa(g, lambda z: round(0.002 * math.ceil(z - 1e-6), 3),
              "SET_PRESSURE_ADVANCE ADVANCE={}")
    _resumen(g, "Torre de pressure advance", [
        "PA = 0,002 × altura en mm (0 abajo → 0,08 arriba). Las marcas del frente van cada 5 mm (= 0,01).",
        "Mirá las esquinas: abajo salen redondeadas/abultadas, arriba con huecos.",
        "Medí la altura donde quedan más filosas y limpias: PA = altura × 0,002. (Elegoo usa 0,04 = 20 mm)."])


def retraccion(a) -> None:
    # "Easy Quick Retraction Test" de MakerWorld (models/28900): dos conos, prueba fija
    # con la retracción del perfil a la temperatura elegida; se mira si quedan hilos.
    stl = _externo("retraccion_makerworld.stl", 28900, "Easy Quick Retraction Test")
    g = slicer.laminar(stl, filamento=a.filamento, nombre=f"calib_retraccion_{a.temp}", orientar=False,
                       ajustes_filamento=_temp(a.temp))
    m = re.search(r"^; retraction_length = ([\d.]+)", g.read_text(encoding="utf-8"), re.M)
    _resumen(g, f"Prueba de retracción a {a.temp} °C", [
        f"Retracción del perfil: {m.group(1) if m else '?'} mm. Sin hilos entre los conos = bien.",
        "Si quedan hilos: bajar 5 °C o subir la retracción y repetir (es rápida)."])


def flujo(a) -> None:
    stl = _modelo("caudal", FLUJO)
    inicio, paso = 5.0, 0.5   # mm³/s en z=1 y aumento por mm
    g = slicer.laminar(stl, filamento=a.filamento, nombre="calib_flujo", orientar=False,
                       capa=0.3, ajustes_proceso={"spiral_mode": "1", "wall_loops": "1",
                       "bottom_shell_layers": "3", "top_shell_layers": "0", "sparse_infill_density": "0%",
                       "outer_wall_line_width": "0.6", "enable_arc_fitting": "0"},
                       ajustes_filamento={**_temp(a.temp), "slow_down_for_layer_cooling": ["0"],
                                          "filament_max_volumetric_speed": ["40"]})
    # la 1ª vuelta del espiral sube la extrusión de 0 a 100 %: no tocarla
    _caudal(g, lambda z: inicio + paso * max(0.0, z - 1), desde_z=1.5)
    _resumen(g, "Prueba de caudal máximo", [
        f"Cilindro de una pared: {inicio:g} mm³/s a 1 mm de altura y +{paso:g} por mm (≈30 mm³/s arriba).",
        "Medí la altura donde la pared empieza a salir con huecos o rayada:",
        f"caudal máx = {inicio:g} + {paso:g} × (altura − 1). Usar ~85 % de ese valor. (Elegoo PLA: 21)."])


BASE_VEL = 1.0   # mm sin tocar (1ª capa y base) en la prueba de velocidad


def _torre_velocidad(niveles: list[int], alto: float) -> str:
    """Torre 30×30 con agujero central (curvas), esquinas vivas y el % grabado en cada nivel."""
    total = BASE_VEL + alto * len(niveles)
    s = [f"difference() {{ cube([30, 30, {total:g}]);",
         f"translate([15, 15, -1]) cylinder(d = 12, h = {total + 2:g}, $fn = 64);"]
    for i, v in enumerate(niveles):
        z0 = BASE_VEL + i * alto
        if i:  # ranura que separa los niveles
            s.append(f"translate([-1, -1, {z0 - 0.3:g}]) cube([32, 1.6, 0.6]);")
        s.append(f'translate([15, 0.59, {z0 + alto / 2:g}]) rotate([90, 0, 0]) '
                 f'linear_extrude(1) text("{v}", size = {min(6, alto * 0.6):g}, '
                 'halign = "center", valign = "center", font = "Liberation Sans:style=Bold");')
    s.append("}")
    return "\n".join(s)


def velocidad(a) -> None:
    """Mismo modelo, cada tramo de altura a otro % de las velocidades del perfil (M220)."""
    niveles = list(range(a.desde, a.hasta + 1, a.paso))
    if a.modelo:
        modelo = Path(a.modelo)
        g = slicer.laminar(modelo, filamento=a.filamento, nombre="calib_velocidad",
                           orientar=False, velocidad=100)
        zs = [_z(l) for l in g.read_text(encoding="utf-8").splitlines() if l.startswith(";Z:")]
        alto = (max(zs) - BASE_VEL) / len(niveles)
    else:
        alto = 10.0
        modelo = _modelo("torre_velocidad", _torre_velocidad(niveles, alto))
        g = slicer.laminar(modelo, filamento=a.filamento, nombre="calib_velocidad",
                           orientar=False, velocidad=100)
    _por_capa(g, lambda z: 100 if z <= BASE_VEL + 1e-6 else
              niveles[min(len(niveles) - 1, int((z - BASE_VEL - 1e-6) // alto))], "M220 S{}")
    with open(g, "a", encoding="utf-8") as fh:  # que la próxima impresión no herede el %
        fh.write("M220 S100 ; calibracion: volver al 100 %\n")
    tramos = [f"{BASE_VEL + i * alto:.0f}–{BASE_VEL + (i + 1) * alto:.0f} mm: {v} %"
              for i, v in enumerate(niveles)]
    _resumen(g, "Prueba de velocidad", [
        "% de las velocidades del perfil Elegoo CC2 (hoy imprimimos al 75 %). De abajo hacia arriba:",
        "   " + " | ".join(tramos),
        "Mirá en cada tramo: esquinas (abultadas o redondeadas), el agujero (redondo y liso),",
        "las paredes (rayas, huecos = falta caudal) y si el número grabado se lee nítido.",
        "Elegí el tramo más rápido que todavía se vea como el de 75 %.",
        "Arriba del 100 % el slicer ya no limita el caudal: huecos ahí = tope del hotend, no del filamento."])


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("prueba", choices=["temperatura", "pa", "retraccion", "flujo", "velocidad", "todas"])
    ap.add_argument("--filamento", default="Elegoo PLA @ECC2")
    ap.add_argument("--temp", type=int, default=210, help="temperatura para pa/retraccion/flujo")
    ap.add_argument("--modelo", help="velocidad: modelo propio (si no, torre de 30×30 con los %% grabados)")
    ap.add_argument("--desde", type=int, default=50, help="velocidad: %% inicial")
    ap.add_argument("--hasta", type=int, default=150, help="velocidad: %% final")
    ap.add_argument("--paso", type=int, default=25, help="velocidad: %% por tramo")
    a = ap.parse_args()
    pruebas = {"temperatura": temperatura, "pa": pa, "retraccion": retraccion, "flujo": flujo,
               "velocidad": velocidad}
    for nombre in (pruebas if a.prueba == "todas" else [a.prueba]):
        pruebas[nombre](a)
    print("\nNo se envió nada a la impresora.")


if __name__ == "__main__":
    main()
