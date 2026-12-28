"""Volumen de purga por cambio de color en la CC2 (mm³), como lo calcula ElegooSlicer.

1. Fórmula de Bambu/Orca/ElegooSlicer (FlushVolCalculator): según la diferencia de luminancia
   y de tono entre el color que sale y el que entra, + el volumen de la boquilla (107 mm³ en
   la CC2), con tope de 800. Verificada contra el benchy multicolor oficial de Elegoo
   (blanco→negro 187, negro→blanco 667, rojo→blanco 693, azul→blanco 768: coinciden).
2. Reglas propias de Elegoo para la CC2 (resources/profiles/Elegoo/flush/flush_volumes.json,
   ElegooSlicer ≥1.5.2.2 "para reducir el sangrado de color"): negro→blanco/amarillo/magenta
   900, negro→verde 810, amarillo→blanco 900. Se aplican a colores parecidos y, siguiendo el
   mismo patrón, a cualquier cambio de oscuro a claro.
"""
from __future__ import annotations

import colorsys
import json
import math

from . import config

VOLUMEN_BOQUILLA = 107     # nozzle_volume del perfil CC2
TOPE_FORMULA = 800
OSCURO_A_CLARO = 900       # patrón de las reglas de Elegoo (negro → colores claros)
DESCONOCIDO = 900          # sin color conocido: lo más seguro
TOLERANCIA_REGLA = 60      # distancia RGB para aplicar una regla de Elegoo

# Modos de purga:
#  normal: lo de ElegooSlicer para la CC2 (fórmula + reglas de Elegoo, negro→claro 900).
#  ahorro: solo la fórmula (sin las reglas de 900) × 0,7, nunca menos que la boquilla.
#          Las guías de multicolor recomiendan bajar el multiplicador a 0,6–0,75 en PLA y
#          probar; puede quedar un leve tinte en el primer tramo del color claro.
MODOS = {"normal": {"reglas": True, "factor": 1.0},
         "ahorro": {"reglas": False, "factor": 0.7}}


def _rgb(h: str) -> tuple[float, float, float] | None:
    h = (h or "").strip().lstrip("#")[:6]
    if len(h) != 6:
        return None
    try:
        return tuple(int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))  # type: ignore[return-value]
    except ValueError:
        return None


def _lum(c) -> float:
    return c[0] * 0.3 + c[1] * 0.59 + c[2] * 0.11


def formula(desde: str, hacia: str) -> int:
    a, b = _rgb(desde), _rgb(hacia)
    if a is None or b is None:
        return DESCONOCIDO
    ha, sa, va = colorsys.rgb_to_hsv(*a)
    hb, sb, vb = colorsys.rgb_to_hsv(*b)
    ra, rb = ha * 2 * math.pi, hb * 2 * math.pi
    dx = math.cos(ra) * sa * va - math.cos(rb) * sb * vb
    dy = math.sin(ra) * sa * va - math.sin(rb) * sb * vb
    hs = min(1.2, math.hypot(dx, dy))
    la, lb = _lum(a), _lum(b)
    if lb >= la:
        lumi = (lb - la) ** 0.7 * 560
    else:
        lumi = (la - lb) * 80
        hs = min(0.67 * vb + 0.33 * va, hs)
    hs_f = 230 * hs
    vol = math.sqrt(max(0.0, hs_f ** 2 + lumi ** 2 - 2 * hs_f * lumi * math.cos(math.radians(120))))
    return min(int(max(vol, 60) + VOLUMEN_BOQUILLA), TOPE_FORMULA)


def _reglas() -> list[tuple[tuple, tuple, int]]:
    try:
        d = json.loads((config.PROFILES / "flush" / "flush_volumes.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    out = []
    for r in d.get("rules", []):
        if not any("Centauri Carbon 2" in n for n in r.get("printer_name", [])):
            continue
        for desde, hacia, vol in r.get("flush_volume_entries", []):
            a, b = _rgb(desde), _rgb(hacia)
            if a and b:
                out.append((a, b, int(vol)))
    return out


def _cerca(a, b) -> bool:
    return math.dist([x * 255 for x in a], [x * 255 for x in b]) <= TOLERANCIA_REGLA


def volumen(desde: str, hacia: str, modo: str = "normal") -> int:
    m = MODOS[modo]
    vol = formula(desde, hacia)
    a, b = _rgb(desde), _rgb(hacia)
    if not m["reglas"]:
        return max(VOLUMEN_BOQUILLA, round(vol * m["factor"]))
    if a is None or b is None:
        return vol
    for ra, rb, rv in _reglas():
        if _cerca(a, ra) and _cerca(b, rb):
            vol = max(vol, rv)
    if _lum(a) < 0.15 and _lum(b) > 0.5:
        vol = max(vol, OSCURO_A_CLARO)
    return vol


def matriz(colores: list[str], modo: str = "normal") -> list[str]:
    """flush_volumes_matrix para Orca (fila = color que sale, columna = el que entra)."""
    n = len(colores)
    return ["0" if i == j else str(volumen(colores[i], colores[j], modo))
            for i in range(n) for j in range(n)]
