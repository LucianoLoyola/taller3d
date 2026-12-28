"""Arma un 3MF multicolor a partir de varias mallas, una por filamento (T1, T2...).

Cada malla queda como un objeto propio con su extrusor en `Metadata/model_settings.config`
(formato Bambu/Orca), en la posición que trae (sin centrar). Laminar con `acomodar=False`
para que Orca no separe las partes:

    from taller3d.multicolor import armar_3mf
    armar_3mf([("cuerpo.stl", 1), ("letras.stl", 2)], "pieza.3mf")
    slicer.laminar(Path("pieza.3mf"), filamento=["PLA", "PLA"], colores=["#2f5fa8", "#ffffff"],
                   orientar=False, acomodar=False)
"""
from __future__ import annotations

import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

import trimesh

_TIPOS = """<?xml version="1.0" encoding="UTF-8"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
 <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
 <Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>
</Types>
"""
_RELS = """<?xml version="1.0" encoding="UTF-8"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
 <Relationship Target="/3D/3dmodel.model" Id="rel-1" Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/>
</Relationships>
"""


def _malla_xml(m: trimesh.Trimesh) -> str:
    v = "".join(f'<vertex x="{x:.4f}" y="{y:.4f}" z="{z:.4f}"/>' for x, y, z in m.vertices)
    t = "".join(f'<triangle v1="{a}" v2="{b}" v3="{c}"/>' for a, b, c in m.faces)
    return f"<mesh><vertices>{v}</vertices><triangles>{t}</triangles></mesh>"


def armar_3mf(partes: list[tuple[str | Path, int]], destino: str | Path,
              nombres: list[str] | None = None) -> Path:
    """partes: [(ruta de la malla, extrusor 1..4)]. Devuelve la ruta del 3MF."""
    destino = Path(destino)
    objetos, items, ajustes = [], [], []
    for i, (ruta, extrusor) in enumerate(partes, start=1):
        m = trimesh.load(ruta, force="mesh")
        nombre = escape(nombres[i - 1] if nombres else Path(ruta).stem)
        objetos.append(f'<object id="{i}" name="{nombre}" type="model">{_malla_xml(m)}</object>')
        items.append(f'<item objectid="{i}" transform="1 0 0 0 1 0 0 0 1 0 0 0" printable="1"/>')
        ajustes.append(
            f'<object id="{i}"><metadata key="name" value="{nombre}"/>'
            f'<metadata key="extruder" value="{extrusor}"/>'
            f'<part id="1" subtype="normal_part"><metadata key="name" value="{nombre}"/>'
            f'<metadata key="extruder" value="{extrusor}"/></part></object>')
    modelo = ('<?xml version="1.0" encoding="UTF-8"?>\n'
              '<model unit="millimeter" xml:lang="en-US" '
              'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02" '
              'xmlns:BambuStudio="http://schemas.bambulab.com/package/2021">\n'
              '<metadata name="Application">BambuStudio-01.10.00.00</metadata>\n'
              '<metadata name="BambuStudio:3mfVersion">1</metadata>\n'
              f'<resources>{"".join(objetos)}</resources>\n<build>{"".join(items)}</build>\n</model>\n')
    config = ('<?xml version="1.0" encoding="UTF-8"?>\n<config>\n' + "\n".join(ajustes)
              + "\n</config>\n")
    with zipfile.ZipFile(destino, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", _TIPOS)
        z.writestr("_rels/.rels", _RELS)
        z.writestr("3D/3dmodel.model", modelo)
        z.writestr("Metadata/model_settings.config", config)
    return destino
