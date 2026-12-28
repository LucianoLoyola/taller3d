"""Miniatura del modelo dentro del G-code, para que la pantalla de la CC2 lo muestre.

Los slicers por línea de comandos (Orca y ElegooSlicer) no renderizan la miniatura
(necesitan OpenGL), y sin ella la CC2 muestra un ícono verde genérico. La CC2 lee el
mismo bloque que escribe ElegooSlicer con interfaz (verificado con el G-code oficial del
benchy del pendrive):

    ; THUMBNAIL_BLOCK_START
    ;
    ; thumbnail begin 144x144 <largo base64>
    ; <PNG en base64, 78 caracteres por línea>
    ; thumbnail end
    ; THUMBNAIL_BLOCK_END

La imagen se dibuja a partir de las trayectorias del propio G-code (paredes y caras
visibles, en vista isométrica, con el color real de cada filamento), así que sirve
igual para STL, 3MF y multicolor.
"""
from __future__ import annotations

import base64
import io
import math
import re
from pathlib import Path

from PIL import Image, ImageDraw

TAM = 144
SUPER = 4  # dibuja a 4x y reduce: bordes suaves
TIPOS_VISIBLES = {"outer wall", "overhang wall", "top surface", "bottom surface", "bridge",
                  "gap infill", "inner wall", "brim", "support", "support interface"}
_AZ, _ELEV = math.radians(35), math.radians(32)
_LUZ = (-0.45, -0.85)  # desde adelante a la izquierda
_RE_NUM = re.compile(r"([XYZEIJ])(-?\d*\.?\d+)")


def _hex_rgb(h: str) -> tuple[int, int, int]:
    h = (h or "").strip().lstrip("#")
    if len(h) < 6:
        return (0xF2, 0x75, 0x4E)
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))  # type: ignore[return-value]


def _colores(texto: str) -> list[tuple[int, int, int]]:
    m = re.search(r"^; filament_colour = (.+)$", texto, re.M)
    if not m:
        return [(0xF2, 0x75, 0x4E)]
    return [_hex_rgb(c) for c in re.split(r"[;,]", m.group(1))]


def _segmentos(texto: str):
    """(x0, y0, x1, y1, z, herramienta, tipo) de cada extrusión visible."""
    x = y = z = 0.0
    tool, tipo, abs_e = 0, "", False
    segs = []
    for linea in texto.splitlines():
        if not linea:
            continue
        c = linea[0]
        if c == ";":
            if linea.startswith(";TYPE:"):
                tipo = linea[6:].strip().lower()
            elif linea.startswith("; FEATURE:"):
                tipo = linea[10:].strip().lower()
            continue
        if c == "T" and linea[1:2].isdigit():
            tool = int(re.match(r"T(\d+)", linea).group(1))
            continue
        if c == "M":
            if linea.startswith("M82"):
                abs_e = True
            elif linea.startswith("M83"):
                abs_e = False
            continue
        if c != "G":
            continue
        cmd = linea.split(None, 1)[0]
        if cmd not in ("G0", "G1", "G2", "G3"):
            continue
        vals = dict(_RE_NUM.findall(linea.split(";", 1)[0]))
        nx = float(vals.get("X", x))
        ny = float(vals.get("Y", y))
        z = float(vals.get("Z", z))
        e = float(vals.get("E", 0) or 0)
        if (not abs_e and e > 0 and cmd != "G0" and (nx != x or ny != y)
                and tipo in TIPOS_VISIBLES):
            segs.append((x, y, nx, ny, z, tool, tipo))
        x, y = nx, ny
    return segs


def _proyectar(px: float, py: float, pz: float) -> tuple[float, float, float]:
    xr = px * math.cos(_AZ) - py * math.sin(_AZ)
    yr = px * math.sin(_AZ) + py * math.cos(_AZ)  # hacia el fondo
    u = xr
    v = pz * math.cos(_ELEV) + yr * math.sin(_ELEV)
    cerca = -yr * math.cos(_ELEV) + pz * math.sin(_ELEV)
    return u, v, cerca


def _tono(rgb, factor: float) -> tuple[int, int, int]:
    lum = (0.299 * rgb[0] + 0.587 * rgb[1] + 0.114 * rgb[2]) / 255
    if lum < 0.18:  # negro: levantarlo a gris oscuro para que se lean las formas
        rgb = tuple(int(c + (70 - c) * 0.8) for c in rgb)
    return tuple(max(0, min(255, int(c * factor))) for c in rgb)  # type: ignore[return-value]


def renderizar(texto: str, tam: int = TAM) -> bytes | None:
    segs = _segmentos(texto)
    if not segs:
        return None
    colores = _colores(texto)
    zmax = max(s[4] for s in segs) or 1.0
    prep = []
    for x0, y0, x1, y1, z, tool, tipo in segs:
        u0, v0, c0 = _proyectar(x0, y0, z)
        u1, v1, c1 = _proyectar(x1, y1, z)
        dx, dy = x1 - x0, y1 - y0
        largo = math.hypot(dx, dy) or 1.0
        if tipo in ("top surface", "bridge"):
            luz = 1.0
        else:  # pared: lambert con la normal horizontal
            nx, ny = dy / largo, -dx / largo
            luz = 0.55 + 0.4 * abs(nx * _LUZ[0] + ny * _LUZ[1])
        luz *= 0.85 + 0.15 * (z / zmax)
        base = colores[tool] if tool < len(colores) else colores[0]
        prep.append(((c0 + c1) / 2, u0, v0, u1, v1, _tono(base, luz)))
    us = [p[1] for p in prep] + [p[3] for p in prep]
    vs = [p[2] for p in prep] + [p[4] for p in prep]
    umin, umax, vmin, vmax = min(us), max(us), min(vs), max(vs)
    lado = tam * SUPER
    escala = lado * 0.88 / max(umax - umin, vmax - vmin, 1e-6)
    ou = (lado - (umax - umin) * escala) / 2
    ov = (lado - (vmax - vmin) * escala) / 2
    ancho = max(1, round(0.5 * escala))
    img = Image.new("RGBA", (lado, lado), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    prep.sort(key=lambda p: p[0])  # lejos primero
    for _, u0, v0, u1, v1, col in prep:
        d.line([(ou + (u0 - umin) * escala, lado - ov - (v0 - vmin) * escala),
                (ou + (u1 - umin) * escala, lado - ov - (v1 - vmin) * escala)],
               fill=col + (255,), width=ancho)
    img = img.resize((tam, tam), Image.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, "PNG", optimize=True)
    return buf.getvalue()


def bloque(png: bytes, tam: int = TAM) -> str:
    b64 = base64.b64encode(png).decode()
    lineas = [f"; {b64[i:i + 78]}" for i in range(0, len(b64), 78)]
    return ("; THUMBNAIL_BLOCK_START\n\n;\n"
            f"; thumbnail begin {tam}x{tam} {len(b64)}\n" + "\n".join(lineas) +
            "\n; thumbnail end\n; THUMBNAIL_BLOCK_END\n\n")


def agregar(gcode: str | Path, png_salida: str | Path | None = None) -> bool:
    """Mete la miniatura en el G-code (reemplaza una existente). True si la agregó."""
    gcode = Path(gcode)
    texto = gcode.read_text(encoding="utf-8", errors="replace")
    texto = re.sub(r"; THUMBNAIL_BLOCK_START\n.*?; THUMBNAIL_BLOCK_END\n*", "", texto, flags=re.S)
    png = renderizar(texto)
    if not png:
        return False
    if png_salida:
        Path(png_salida).write_bytes(png)
    # después del último HEADER_BLOCK_END de la cabecera (Orca escribe dos)
    cabecera = texto[:5000]
    fin = cabecera.rfind("; HEADER_BLOCK_END\n")
    pos = fin + len("; HEADER_BLOCK_END\n") if fin != -1 else 0
    texto = texto[:pos] + "\n" + bloque(png) + texto[pos:]
    gcode.write_text(texto, encoding="utf-8", newline="\n")
    return True
