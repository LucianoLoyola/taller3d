"""Renderizado (OpenSCAD), laminado (OrcaSlicer CLI, con los perfiles CC2 de ElegooSlicer) y análisis de G-code.

Notas sobre el consumo:
- El slicer informa "filament used [mm]/[cm3]" por filamento a partir de las
  extrusiones del G-code.
- La CC2 purga con el comando de firmware ``M6211 ... L<mm> T<n>`` (carga inicial
  y cada cambio de color del Canvas). Esas purgas NO están en las estadísticas
  del slicer, así que se suman aparte, atribuidas al filamento que entra (T<n>).
"""
from __future__ import annotations

import json
import logging
import math
import re
import shutil
import subprocess
import zipfile
from dataclasses import asdict, dataclass, field
from pathlib import Path

from . import config, purga

log = logging.getLogger("taller3d.slicer")

DIAMETRO_MM = 1.75
EXT_MODELO = {".stl", ".3mf", ".obj", ".step", ".stp", ".scad"}
EXT_GCODE = {".gcode"}

# Evita que se abra una consola al llamar procesos desde pythonw.
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class SlicerError(RuntimeError):
    pass


@dataclass
class FilamentoUso:
    indice: int                 # extrusor / slot T<n>
    tipo: str = ""
    color: str = ""
    perfil: str = ""
    modelo_mm: float = 0.0      # según estadísticas del slicer
    purga_mm: float = 0.0       # M6211 L<mm>

    @property
    def total_mm(self) -> float:
        return self.modelo_mm + self.purga_mm

    def cm3(self, mm: float, diametro: float = DIAMETRO_MM) -> float:
        return mm * math.pi * (diametro / 2) ** 2 / 1000


@dataclass
class AnalisisGcode:
    gcode: str
    tiempo_s: int = 0
    tiempo_txt: str = ""
    capas: int | None = None
    altura_capa: float | None = None
    relleno: str = ""
    soportes: bool = False
    cambios_color: int = 0
    filamentos: list[FilamentoUso] = field(default_factory=list)

    def to_dict(self) -> dict:
        d = asdict(self)
        for f, src in zip(d["filamentos"], self.filamentos):
            f["total_mm"] = src.total_mm
        return d


# --------------------------------------------------------------------------- perfiles
#
# Los perfiles de Elegoo heredan ("inherits") de perfiles base. El CLI del slicer
# NO resuelve esa cadena al recibir un archivo suelto, así que sin aplanarlos se
# lamina con valores genéricos (velocidades de 60 mm/s, cama a 45 °C, etc.).

PERFILES_PLANOS = config.DATA / "perfiles"
PLACA = "Textured PEI Plate"  # placa que trae la CC2
_indices: dict[str, dict[str, Path]] = {}


def _indice(categoria: str) -> dict[str, Path]:
    if categoria not in _indices:
        idx = {}
        for p in (config.PROFILES / categoria).rglob("*.json"):
            try:
                nombre = json.loads(p.read_text(encoding="utf-8")).get("name")
            except (json.JSONDecodeError, UnicodeDecodeError):
                continue
            if nombre:
                idx[nombre] = p
        _indices[categoria] = idx
    return _indices[categoria]


def aplanar(path: Path, categoria: str, cambios: dict | None = None, sufijo: str = "") -> Path:
    """Combina la cadena de herencia de un perfil en un único JSON listo para el CLI."""
    cadena = []
    actual: Path | None = path
    while actual is not None:
        datos = json.loads(actual.read_text(encoding="utf-8"))
        cadena.append(datos)
        padre = datos.get("inherits")
        actual = _indice(categoria).get(padre) if padre else None
        if padre and actual is None:
            raise SlicerError(f"No encuentro el perfil base '{padre}' de {path.name}")
    plano: dict = {}
    for datos in reversed(cadena):
        plano.update(datos)
    plano.pop("inherits", None)
    plano["name"] = cadena[0]["name"]
    if cambios:
        plano.update(cambios)
    PERFILES_PLANOS.mkdir(parents=True, exist_ok=True)
    sufijo = ("_custom" if cambios else "") + sufijo
    destino = PERFILES_PLANOS / f"{categoria}_{nombre_seguro(plano['name'])}{sufijo}.json"
    destino.write_text(json.dumps(plano, indent=1), encoding="utf-8")
    return destino


def perfiles_filamento() -> list[str]:
    """Nombres de perfiles de filamento CC2 disponibles, ej. 'Elegoo PLA @ECC2' (+ propios)."""
    return sorted(config.PERFILES_PROPIOS) + sorted(p.stem for p in config.FILAMENT_DIR.glob("*@ECC2.json"))


def _perfil_filamento(nombre: str) -> tuple[Path, dict]:
    """Perfil base + cambios. Los propios (config.PERFILES_PROPIOS) son un perfil de Elegoo calibrado."""
    propio = config.PERFILES_PROPIOS.get(nombre)
    if propio:
        return _perfil_path(propio["base"]), dict(propio["cambios"])
    return _perfil_path(nombre), {}


def _perfil_path(nombre: str) -> Path:
    exacto = config.FILAMENT_DIR / f"{nombre}.json"
    if exacto.exists():
        return exacto
    exacto = config.FILAMENT_DIR / f"Elegoo {nombre} @ECC2.json"
    if exacto.exists():
        return exacto
    candidatos = sorted(config.FILAMENT_DIR.glob(f"*{nombre}*@ECC2.json"))
    if not candidatos:
        raise SlicerError(f"Perfil de filamento '{nombre}' no encontrado")
    return candidatos[0]


# --------------------------------------------------------------------------- pipeline

def render_scad(scad: Path) -> Path:
    stl = scad.with_suffix(".stl")
    r = subprocess.run([str(config.OPENSCAD), "--backend=manifold", "-o", str(stl), str(scad)],
                       capture_output=True, text=True, errors="replace", creationflags=_NO_WINDOW)
    if r.returncode != 0 or not stl.exists():
        raise SlicerError("OpenSCAD falló:\n" + (r.stderr or r.stdout)[-2000:])
    return stl


# Velocidades/aceleraciones del perfil que se escalan con `velocidad` (%). No se tocan
# la 1ª capa, puentes, voladizos ni planchado (ya son lentos y críticos).
_VELOCIDADES = ("outer_wall_speed", "inner_wall_speed", "sparse_infill_speed",
                "internal_solid_infill_speed", "top_surface_speed", "gap_infill_speed",
                "support_speed", "support_interface_speed", "travel_speed")
_ACELERACIONES = ("default_acceleration", "outer_wall_acceleration", "top_surface_acceleration",
                  "inner_wall_acceleration", "travel_acceleration")


def _escalar_velocidad(base: dict, pct: int) -> dict[str, str]:
    """Valores del perfil multiplicados por pct/100 (las aceleraciones 0 = 'por defecto' se dejan)."""
    f = pct / 100
    cambios = {}
    for k in _VELOCIDADES + _ACELERACIONES:
        v = str(base.get(k, ""))
        try:
            n = float(v)
        except ValueError:
            continue  # porcentajes o vacíos
        if n > 0:
            cambios[k] = str(round(n * f))
    return cambios


def _proceso(capa: float | None, relleno: int | None, soportes: bool, brim: bool,
             velocidad: int = 100, extra: dict | None = None) -> Path:
    cambios: dict[str, str] = {"curr_bed_type": PLACA}
    if velocidad and velocidad != 100:
        base = json.loads(aplanar(config.PROCESS_PROFILE, "process").read_text(encoding="utf-8"))
        cambios.update(_escalar_velocidad(base, velocidad))
    if capa:
        cambios["layer_height"] = str(capa)
    if relleno is not None:
        cambios["sparse_infill_density"] = f"{relleno}%"
    if soportes:
        cambios["enable_support"] = "1"
        cambios["support_type"] = "tree(auto)"
    if brim:
        cambios["brim_type"] = "outer_only"
        cambios["brim_width"] = "5"
    if extra:
        cambios.update(extra)
    if cambios.get("enable_support") == "1":
        for k, v in _soportes_faciles(capa).items():
            cambios.setdefault(k, v)
    return aplanar(config.PROCESS_PROFILE, "process", cambios)


def _soportes_faciles(capa: float | None) -> dict[str, str]:
    """Soportes que se despegan sin dañar la pieza (Spider-Noir 2026-12: con capa 0.16 la
    separación de 0.2 mm quedaba en 1 capa y los soportes se soldaban a la figura).
    Los soportes van en la grilla de capas del objeto (la torre de purga lo exige), así que la
    separación se redondea a capas: con capas finas se dejan 2."""
    capa = capa or 0.2
    gap = capa if capa >= 0.2 else min(2 * capa, 0.32)
    return {
        "support_style": "organic",            # pocas puntas finas, se quitan enteras
        "support_top_z_distance": f"{gap:.2f}",
        "support_object_xy_distance": "0.5",   # no se pega a los costados
        "tree_support_tip_diameter": "0.6",    # marcas más chicas
        "tree_support_top_rate": "20%",        # menos puntos de contacto
        "support_interface_top_layers": "2",
        "support_interface_spacing": "0.5",
    }


def nombre_seguro(texto: str) -> str:
    limpio = re.sub(r"[^A-Za-z0-9_-]+", "_", texto).strip("_")
    return (limpio or "modelo")[:60]


def _3mf_sin_config(path: Path, trabajo: Path) -> Path:
    """Copia del 3MF sin la configuración del autor (Metadata/project_settings.config).
    Los ajustes salen de nuestros perfiles igual, y los de Bambu Studio nuevos a veces traen
    valores que Orca rechaza (ej. raft_first_layer_expansion = -1). La geometría, la pintura
    de colores/soportes y las piezas negativas se conservan."""
    with zipfile.ZipFile(path) as z:
        if "Metadata/project_settings.config" not in z.namelist():
            return path
        destino = trabajo / path.name
        with zipfile.ZipFile(destino, "w", zipfile.ZIP_DEFLATED) as out:
            for item in z.infolist():
                if item.filename != "Metadata/project_settings.config":
                    out.writestr(item, z.read(item.filename))
    return destino


def laminar(modelo: Path, *, filamento: str | list[str] = "Elegoo PLA @ECC2", capa: float | None = None,
            relleno: int | None = None, soportes: bool = False, brim: bool = False,
            orientar: bool = True, nombre: str | None = None, copias: int = 1,
            acomodar: bool = True, velocidad: int | None = None,
            ajustes_proceso: dict | None = None, ajustes_filamento: dict | None = None,
            colores: list[str] | None = None, purga_modo: str = "normal") -> Path:
    """Lamina un modelo para la CC2 y devuelve la ruta del .gcode resultante.

    acomodar=False respeta la posición X/Y del modelo en la cama (no lo centra).
    velocidad: % de las velocidades del perfil Elegoo (por defecto config.VELOCIDAD_PCT).
    ajustes_proceso / ajustes_filamento: claves del perfil a pisar (ej. calibraciones).
    filamento: un perfil, o una lista (multicolor: T1, T2... en el orden del 3MF pintado).
    colores / purga_modo: colores reales de cada T y "normal" o "ahorro" (taller3d/purga.py).
    """
    if velocidad is None:
        velocidad = config.VELOCIDAD_PCT
    modelo = Path(modelo).resolve()
    modelo_original = modelo
    if modelo.suffix.lower() == ".scad":
        modelo = render_scad(modelo)
    nombre = nombre_seguro(nombre or modelo.stem)
    trabajo = config.GCODE_DIR / nombre
    if trabajo.exists():
        shutil.rmtree(trabajo)
    trabajo.mkdir(parents=True)
    if modelo.suffix.lower() == ".3mf":
        modelo = _3mf_sin_config(modelo, trabajo)
    filamentos = [filamento] if isinstance(filamento, str) else list(filamento)
    extra = dict(ajustes_proceso or {})
    if len(filamentos) > 1:
        # La CC2 purga en cada cambio lo que dice el G-code (M6211 L[flush_length]); la matriz
        # se calcula como ElegooSlicer (taller3d/purga.py) con los colores reales. Sin colores:
        # 900 mm³ en todos los cambios (lo más seguro).
        cols = list(colores or []) + [""] * len(filamentos)
        extra.setdefault("flush_volumes_matrix", purga.matriz(cols[:len(filamentos)], purga_modo))
        extra.setdefault("flush_multiplier", ["1"])
        # Torre solo en las capas con cambio de color (opción "de desarrollador" del GUI).
        # Se verifica al final que la bajada hasta la torre no choque (_caida_torre).
        extra.setdefault("wipe_tower_no_sparse_layers", "1")
    torre_auto = len(filamentos) > 1 and "wipe_tower_no_sparse_layers" not in (ajustes_proceso or {})
    proceso = _proceso(capa, relleno, soportes, brim, velocidad, extra)
    maquina = aplanar(config.MACHINE_PROFILE, "machine")
    fils = []
    for i, nombre_fil in enumerate(filamentos):
        base_fil, cambios_fil = _perfil_filamento(nombre_fil)
        cambios_fil.update(ajustes_filamento or {})
        if len(filamentos) > 1:
            # Con el mismo nombre en dos T, Orca cree que hay un solo filamento y apaga la
            # torre de purga ("disable prime tower for only one filament").
            cambios_fil["name"] = f"{nombre_fil} T{i + 1}"
            cambios_fil["filament_settings_id"] = [f"{nombre_fil} T{i + 1}"]
        if colores and i < len(colores) and colores[i]:
            # Orca calcula la purga de cada cambio a partir de estos colores
            cambios_fil["filament_colour"] = [colores[i]]
            cambios_fil["default_filament_colour"] = [colores[i]]
        fils.append(str(aplanar(base_fil, "filament", cambios_fil or None,
                                f"_T{i + 1}" if len(filamentos) > 1 else "")))
    cmd = [str(config.SLICER), "--slice", "0", "--arrange", "1" if acomodar else "0",
           "--orient", "1" if orientar else "0",
           "--load-settings", f"{maquina};{proceso}",
           "--load-filaments", ";".join(fils),
           "--outputdir", str(trabajo), *([str(modelo)] * max(copias, 1))]
    r = subprocess.run(cmd, capture_output=True, text=True, errors="replace",
                       creationflags=_NO_WINDOW, timeout=1800)
    (trabajo / "slice.log").write_text(r.stdout + r.stderr, encoding="utf-8")
    placas = sorted(trabajo.glob("plate_*.gcode"))
    if (r.returncode != 0 or not placas) and torre_auto and "No sparse layers" in r.stdout + r.stderr:
        # Orca rechaza la torre "sin capas dispersas" según dónde quedan las piezas respecto de
        # la torre (pasó con guías largas acomodadas a mano). Torre completa: unos gramos más.
        log.info("%s: Orca rechazó la torre sin capas dispersas; torre completa", nombre)
        return laminar(modelo_original, filamento=filamento, capa=capa, relleno=relleno,
                       soportes=soportes, brim=brim, orientar=orientar, nombre=nombre,
                       copias=copias, acomodar=acomodar, velocidad=velocidad,
                       ajustes_proceso={**(ajustes_proceso or {}), "wipe_tower_no_sparse_layers": "0"},
                       ajustes_filamento=ajustes_filamento, colores=colores, purga_modo=purga_modo)
    if r.returncode != 0 or not placas:
        cola = (r.stdout + r.stderr)[-1500:]
        raise SlicerError(f"OrcaSlicer falló (código {r.returncode}). "
                          f"¿El modelo entra en 256×256×256 mm?\n{cola}")
    if len(placas) > 1:
        # Al acomodar, Orca manda a otra placa lo que no entra; quedarse con la 1ª imprimiría
        # solo una parte (2026-12-28: de 12 guías de 240 mm salían 10, y la estimación mentía).
        raise SlicerError(f"Las piezas no entran en una sola cama: Orca las repartió en "
                          f"{len(placas)} placas. Acomodarlas a mano (acomodar=False) o "
                          f"laminarlas en tandas.")
    gcode = config.GCODE_DIR / f"{nombre}.gcode"
    shutil.move(str(placas[0]), gcode)
    if torre_auto and _caida_torre(gcode) > CAIDA_TORRE_MAX_MM:
        # La boquilla bajaría junto a una pieza alta: la viga del eje X (36 mm sobre la
        # boquilla en la CC2) o el cabezal la chocarían. Torre normal, en todas las capas.
        log.info("%s: torre sin capas dispersas insegura (bajada %.1f mm); torre completa",
                 gcode.name, _caida_torre(gcode))
        return laminar(modelo_original, filamento=filamento, capa=capa, relleno=relleno,
                       soportes=soportes, brim=brim, orientar=orientar, nombre=nombre,
                       copias=copias, acomodar=acomodar, velocidad=velocidad,
                       ajustes_proceso={**(ajustes_proceso or {}), "wipe_tower_no_sparse_layers": "0"},
                       ajustes_filamento=ajustes_filamento, colores=colores, purga_modo=purga_modo)
    try:  # sin miniatura la pantalla de la CC2 muestra un ícono genérico
        from . import miniatura
        miniatura.agregar(gcode)
    except Exception as e:  # noqa: BLE001
        log.warning("no pude agregar la miniatura a %s: %r", gcode.name, e)
    return gcode


def extraer_gcode_3mf(path: Path) -> Path:
    """Saca el G-code de un .gcode.3mf exportado por ElegooSlicer/OrcaSlicer."""
    with zipfile.ZipFile(path) as z:
        nombres = sorted(n for n in z.namelist() if re.match(r"Metadata/plate_\d+\.gcode$", n))
        if not nombres:
            raise SlicerError("El .3mf no contiene G-code laminado (Metadata/plate_N.gcode).")
        destino = config.GCODE_DIR / f"{nombre_seguro(path.name.split('.')[0])}.gcode"
        with z.open(nombres[0]) as src, open(destino, "wb") as dst:
            shutil.copyfileobj(src, dst)
    return destino


def es_gcode_3mf(path: Path) -> bool:
    if not path.name.lower().endswith(".3mf"):
        return False
    try:
        with zipfile.ZipFile(path) as z:
            return any(re.match(r"Metadata/plate_\d+\.gcode$", n) for n in z.namelist())
    except zipfile.BadZipFile:
        return False


# --------------------------------------------------------------------------- análisis

def _segundos(txt: str) -> int:
    total = 0
    for valor, unidad in re.findall(r"(\d+)\s*([dhms])", txt):
        total += int(valor) * {"d": 86400, "h": 3600, "m": 60, "s": 1}[unidad]
    return total


def _lista(valor: str, sep: str = ",") -> list[str]:
    return [v.strip().strip('"') for v in valor.split(sep)]


# Bajada máxima admitida hasta la torre con wipe_tower_no_sparse_layers. El cabezal de la
# CC2 tiene 65 mm de radio de despeje y la viga del eje X pasa 36 mm sobre la boquilla, así
# que bajar junto a una pieza alta la choca; solo se acepta casi sin bajada.
CAIDA_TORRE_MAX_MM = 2.0


def _caida_torre(gcode: Path) -> float:
    """Máxima diferencia entre la altura de la capa y la Z a la que se imprime la torre."""
    capa_z, en_torre, caida = 0.0, False, 0.0
    with open(gcode, encoding="utf-8", errors="replace") as fh:
        for linea in fh:
            if linea.startswith(";Z:"):
                capa_z = float(linea[3:] or 0)
            elif linea.startswith(";TYPE:"):
                en_torre = linea.startswith(";TYPE:Prime tower")
            elif en_torre and linea.startswith("G1 Z"):
                m = re.match(r"G1 Z(-?[\d.]+)", linea)
                if m:
                    caida = max(caida, capa_z - float(m.group(1)))
    return caida


def analizar_gcode(path: Path) -> AnalisisGcode:
    """Extrae tiempo, capas y consumo por filamento (incluida la purga)."""
    path = Path(path)
    cab: dict[str, str] = {}
    purgas: dict[int, float] = {}
    purgas_cambio: dict[int, float] = {}   # sin la carga inicial (M6211 A1 ...)
    cambios = 0
    orca = False
    with open(path, encoding="utf-8", errors="replace") as fh:
        for linea in fh:
            if linea.startswith("; ") and " = " in linea:
                k, _, v = linea[2:].partition(" = ")
                cab.setdefault(k.strip(), v.strip())
            elif linea.startswith("M6211"):
                t = re.search(r"\bT(\d+)", linea)
                largo = re.search(r"\bL([\d.]+)", linea)
                if t and largo:
                    idx = int(t.group(1))
                    purgas[idx] = purgas.get(idx, 0.0) + float(largo.group(1))
                    if not re.search(r"A1", linea):
                        purgas_cambio[idx] = purgas_cambio.get(idx, 0.0) + float(largo.group(1))
                    cambios += 1
            elif linea.startswith("; generated by OrcaSlicer"):
                orca = True
            elif linea.startswith("; total layer number:"):
                cab["total layer number"] = linea.split(":", 1)[1].strip()

    tiempo_txt = cab.get("estimated printing time (normal mode)", "")
    usados = [float(x) for x in _lista(cab.get("filament used [mm]", "0")) if x]
    if orca:
        # Orca ya suma en sus estadísticas la purga de cada cambio de color (la misma que
        # después pide con M6211 L<mm>): se resta para no contarla dos veces.
        usados = [max(0.0, u - purgas_cambio.get(i, 0.0)) for i, u in enumerate(usados)]
    tipos = _lista(cab.get("filament_type", ""), ";")
    colores = _lista(cab.get("filament_colour", ""), ";")
    perfiles = _lista(cab.get("filament_settings_id", ""), ";")

    n = max(len(usados), (max(purgas) + 1) if purgas else 0, 1)
    filamentos = []
    for i in range(n):
        uso = FilamentoUso(
            indice=i,
            tipo=tipos[i] if i < len(tipos) else "",
            color=colores[i] if i < len(colores) else "",
            perfil=perfiles[i] if i < len(perfiles) else "",
            modelo_mm=usados[i] if i < len(usados) else 0.0,
            purga_mm=purgas.get(i, 0.0),
        )
        if uso.total_mm > 0 or n == 1:
            filamentos.append(uso)

    capas = cab.get("total layer number")
    altura = cab.get("layer_height")
    return AnalisisGcode(
        gcode=str(path),
        tiempo_s=_segundos(tiempo_txt),
        tiempo_txt=tiempo_txt,
        capas=int(capas) if capas and capas.isdigit() else None,
        altura_capa=float(altura) if altura else None,
        relleno=cab.get("sparse_infill_density", ""),
        soportes=cab.get("enable_support", "0") == "1",
        cambios_color=max(cambios - 1, 0),  # la primera M6211 es la carga inicial
        filamentos=filamentos,
    )
