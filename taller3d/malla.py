"""Edición de mallas (STL/3MF/OBJ) para adaptar modelos de la comunidad.

Usa trimesh para cargar/transformar (incluye .3mf de MakerWorld/Bambu con
componentes en 3D/Objects/*.model) y manifold3d para booleanas robustas.
"""
from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

import numpy as np
import trimesh

from . import config

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
EJES = {"x": 0, "y": 1, "z": 2}
CAMA = (256.0, 256.0, 256.0)


class MallaError(RuntimeError):
    pass


# --------------------------------------------------------------------------- carga / guardado

def cargar(path: str | Path) -> trimesh.Trimesh:
    """Carga STL/OBJ/3MF como una sola malla (respeta la posición de cada objeto del 3MF)."""
    path = Path(path)
    if not path.exists():
        raise MallaError(f"No existe {path}")
    try:
        m = trimesh.load(path, force="mesh")
    except Exception as e:  # noqa: BLE001
        raise MallaError(f"No se pudo leer {path.name}: {e}") from e
    if not isinstance(m, trimesh.Trimesh) or not len(m.faces):
        raise MallaError(f"{path.name} no contiene geometría")
    return m


def objetos(path: str | Path) -> list[tuple[str, trimesh.Trimesh]]:
    """Lista los objetos de un 3MF/OBJ con varias partes, ya ubicados en su posición."""
    escena = trimesh.load(Path(path), force="scene")
    out = []
    for nodo in escena.graph.nodes_geometry:
        transform, geom = escena.graph[nodo]
        m = escena.geometry[geom].copy()
        m.apply_transform(transform)
        nombre = m.metadata.get("name") or str(nodo)
        out.append((str(nombre), m))
    return out


def guardar(m: trimesh.Trimesh, path: str | Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    m.export(path)
    return path


# --------------------------------------------------------------------------- información

def info(m: trimesh.Trimesh, densidad: float = 1.24) -> dict:
    ext = m.bounds[1] - m.bounds[0]
    vol = abs(m.volume) / 1000 if m.is_volume else None
    return {
        "tamaño_mm": [round(float(v), 2) for v in ext],
        "min_mm": [round(float(v), 2) for v in m.bounds[0]],
        "triangulos": int(len(m.faces)),
        "cerrada": bool(m.is_watertight),
        "volumen_cm3": round(vol, 2) if vol else None,
        "gramos_macizo": round(vol * densidad, 1) if vol else None,
        "entra_en_cama": bool(all(e <= c for e, c in zip(ext, CAMA))),
        "piezas": len(m.split(only_watertight=False)) if len(m.faces) < 2_000_000 else None,
    }


# --------------------------------------------------------------------------- transformaciones

def apoyar(m: trimesh.Trimesh, centrar: bool = True) -> trimesh.Trimesh:
    """Apoya la pieza en Z=0 y (opcional) la centra en la cama."""
    m = m.copy()
    lo, hi = m.bounds
    dx = CAMA[0] / 2 - (lo[0] + hi[0]) / 2 if centrar else 0
    dy = CAMA[1] / 2 - (lo[1] + hi[1]) / 2 if centrar else 0
    m.apply_translation([dx, dy, -lo[2]])
    return m


def escalar(m: trimesh.Trimesh, factor: float | None = None, x: float | None = None,
            y: float | None = None, z: float | None = None, uniforme: bool = False) -> trimesh.Trimesh:
    """Escala por factor, o a una medida final por eje (mm).

    uniforme=True con una sola medida mantiene las proporciones.
    """
    ext = m.bounds[1] - m.bounds[0]
    f = np.ones(3)
    if factor:
        f[:] = factor
    objetivos = {0: x, 1: y, 2: z}
    dados = {i: v for i, v in objetivos.items() if v}
    if dados:
        if uniforme:
            if len(dados) != 1:
                raise MallaError("Con --uniforme indicá una sola medida")
            (i, v), = dados.items()
            f[:] = v / ext[i]
        else:
            for i, v in dados.items():
                f[i] = v / ext[i]
    m = m.copy()
    m.apply_transform(np.diag([*f, 1.0]))
    return m


def rotar(m: trimesh.Trimesh, x: float = 0, y: float = 0, z: float = 0) -> trimesh.Trimesh:
    m = m.copy()
    for ang, eje in ((x, [1, 0, 0]), (y, [0, 1, 0]), (z, [0, 0, 1])):
        if ang:
            m.apply_transform(trimesh.transformations.rotation_matrix(np.radians(ang), eje,
                                                                      m.centroid))
    return m


def espejar(m: trimesh.Trimesh, eje: str) -> trimesh.Trimesh:
    d = [1.0, 1.0, 1.0]
    d[EJES[eje]] = -1.0
    m = m.copy()
    m.apply_transform(np.diag([*d, 1.0]))  # trimesh corrige el orden de las caras
    return m


def mover(m: trimesh.Trimesh, dx: float = 0, dy: float = 0, dz: float = 0) -> trimesh.Trimesh:
    m = m.copy()
    m.apply_translation([dx, dy, dz])
    return m


# --------------------------------------------------------------------------- booleanas

def _manifold(m: trimesh.Trimesh):
    import manifold3d as mf
    malla = mf.Mesh(vert_properties=np.asarray(m.vertices, dtype=np.float32),
                    tri_verts=np.asarray(m.faces, dtype=np.uint32))
    s = mf.Manifold(malla)
    if s.status() != mf.Error.NoError:
        reparada = reparar(m)
        malla = mf.Mesh(vert_properties=np.asarray(reparada.vertices, dtype=np.float32),
                        tri_verts=np.asarray(reparada.faces, dtype=np.uint32))
        s = mf.Manifold(malla)
        if s.status() != mf.Error.NoError:
            raise MallaError(f"La malla no es cerrada/manifold ({s.status()}); no se pueden hacer booleanas")
    return s


def _trimesh(s) -> trimesh.Trimesh:
    out = s.to_mesh()
    return trimesh.Trimesh(vertices=out.vert_properties[:, :3], faces=out.tri_verts, process=True)


def booleana(a: trimesh.Trimesh, b: trimesh.Trimesh, op: str) -> trimesh.Trimesh:
    sa, sb = _manifold(a), _manifold(b)
    res = {"unir": sa + sb, "restar": sa - sb, "intersecar": sa ^ sb}[op]
    return _trimesh(res)


def cortar(m: trimesh.Trimesh, eje: str, en: float, conservar: str = "abajo") -> trimesh.Trimesh:
    """Corta con un plano perpendicular a `eje` en la coordenada `en` (mm, absoluta).

    conservar: "abajo" deja la parte con coordenada menor a `en`; "arriba", la mayor.
    """
    i = EJES[eje]
    caja_min, caja_max = m.bounds[0] - 10, m.bounds[1] + 10
    if conservar == "abajo":
        caja_max[i] = en
    else:
        caja_min[i] = en
    return booleana(m, trimesh.creation.box(bounds=[caja_min, caja_max]), "intersecar")


def agujero(m: trimesh.Trimesh, a: float, b: float, diametro: float, eje: str = "z",
            desde: float | None = None, profundidad: float | None = None) -> trimesh.Trimesh:
    """Perfora un cilindro paralelo a `eje`.

    (a, b) son las coordenadas en los otros dos ejes, en orden: eje z → (x, y);
    eje x → (y, z); eje y → (x, z). Sin `profundidad` es pasante. Con `profundidad`,
    entra desde la cara de coordenada máxima (o desde `desde`) hacia abajo.
    """
    i = EJES[eje]
    lo, hi = m.bounds
    otros = [k for k in range(3) if k != i]
    if profundidad:
        tope = desde if desde is not None else hi[i]
        largo, centro_eje = profundidad + 1, tope - profundidad / 2 + 0.5
    else:
        largo, centro_eje = hi[i] - lo[i] + 20, (lo[i] + hi[i]) / 2
    cil = trimesh.creation.cylinder(radius=diametro / 2, height=largo, sections=96)
    if eje == "x":
        cil.apply_transform(trimesh.transformations.rotation_matrix(np.pi / 2, [0, 1, 0]))
    elif eje == "y":
        cil.apply_transform(trimesh.transformations.rotation_matrix(np.pi / 2, [1, 0, 0]))
    pos = [0.0, 0.0, 0.0]
    pos[i] = centro_eje
    pos[otros[0]], pos[otros[1]] = a, b
    cil.apply_translation(pos)
    return booleana(m, cil, "restar")


def reparar(m: trimesh.Trimesh) -> trimesh.Trimesh:
    m = m.copy()
    m.merge_vertices()
    m.update_faces(m.nondegenerate_faces())
    m.update_faces(m.unique_faces())
    m.remove_unreferenced_vertices()
    trimesh.repair.fill_holes(m)
    trimesh.repair.fix_normals(m)
    return m


# --------------------------------------------------------------------------- vista previa

def vista(path: str | Path, png: str | Path, angulo: str = "iso", tam: tuple[int, int] = (900, 700)) -> Path:
    """Renderiza un STL a PNG con OpenSCAD. angulo: iso | frente | lado | arriba."""
    camaras = {"iso": "0,0,0,55,0,25,0", "frente": "0,0,0,90,0,0,0",
               "lado": "0,0,0,90,0,90,0", "arriba": "0,0,0,0,0,0,0"}
    path, png = Path(path).resolve(), Path(png)
    with tempfile.TemporaryDirectory() as tmp:
        scad = Path(tmp) / "vista.scad"
        scad.write_text(f'import("{path.as_posix()}");', encoding="utf-8")
        r = subprocess.run([str(config.OPENSCAD), "-o", str(png), f"--imgsize={tam[0]},{tam[1]}",
                            f"--camera={camaras[angulo]}", "--viewall", "--autocenter",
                            "--colorscheme=Tomorrow", str(scad)],
                           capture_output=True, text=True, errors="replace",
                           creationflags=_NO_WINDOW, timeout=600)
        if not png.exists():
            raise MallaError("No se pudo renderizar la vista: " + (r.stderr or "")[-500:])
    return png
