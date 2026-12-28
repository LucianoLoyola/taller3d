"""Persistencia SQLite: inventario de filamento, configuración y trabajos."""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from typing import Any, Iterator

from . import config

DEFAULTS: dict[str, Any] = {
    "moneda": "ARS",
    "precio_kwh": 150.0,            # $/kWh de tu factura
    "consumo_w": 150.0,             # consumo medio de la CC2 imprimiendo
    "precio_impresora": 900000.0,   # para amortizar la máquina
    "vida_util_h": 5000.0,          # horas en las que la amortizás
    "mantenimiento_h": 50.0,        # $/h (boquillas, PEI, correas, lubricante)
    "mano_obra_h": 5000.0,          # $/h de tu tiempo
    "minutos_preparacion": 10.0,    # preparar, retirar y limpiar por trabajo
    "purga_extra_g": 0.5,           # línea de purga / skirt no contabilizados
    "factor_falla_pct": 10.0,       # colchón por impresiones fallidas
    "margen_pct": 80.0,             # ganancia sobre el costo
    "extras_fijos": 0.0,            # embalaje, etc. por pedido
    "redondeo": 100.0,              # redondear el precio final a múltiplos de...
    "densidad_default": 1.24,
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS filamentos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    marca TEXT NOT NULL DEFAULT '',
    material TEXT NOT NULL DEFAULT 'PLA',
    color_nombre TEXT NOT NULL DEFAULT '',
    color_hex TEXT NOT NULL DEFAULT '#cccccc',
    peso_inicial_g REAL NOT NULL DEFAULT 1000,
    peso_restante_g REAL NOT NULL DEFAULT 1000,
    precio_kg REAL NOT NULL DEFAULT 0,
    densidad REAL NOT NULL DEFAULT 1.24,
    perfil_slicer TEXT NOT NULL DEFAULT 'Elegoo PLA @ECC2',
    bandeja INTEGER,               -- slot del Canvas (0-3) o NULL
    notas TEXT NOT NULL DEFAULT '',
    activo INTEGER NOT NULL DEFAULT 1,
    creado TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS ajustes (
    clave TEXT PRIMARY KEY,
    valor TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS trabajos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    creado TEXT NOT NULL,
    nombre TEXT NOT NULL,
    archivo TEXT NOT NULL,
    gcode TEXT NOT NULL,
    cantidad INTEGER NOT NULL DEFAULT 1,
    analisis TEXT NOT NULL,        -- JSON de AnalisisGcode
    asignacion TEXT NOT NULL,      -- JSON {indice: filamento_id}
    presupuesto TEXT NOT NULL,     -- JSON del desglose
    precio REAL NOT NULL,
    estado TEXT NOT NULL DEFAULT 'presupuesto',   -- presupuesto | enviado
    enviado TEXT,
    nombre_remoto TEXT
);
"""


def _ahora() -> str:
    return datetime.now().isoformat(timespec="seconds")


@contextmanager
def conexion() -> Iterator[sqlite3.Connection]:
    con = sqlite3.connect(config.DB_PATH)
    con.row_factory = sqlite3.Row
    try:
        yield con
        con.commit()
    finally:
        con.close()


def init() -> None:
    with conexion() as con:
        con.executescript(SCHEMA)


# --------------------------------------------------------------------------- ajustes

def ajustes() -> dict[str, Any]:
    out = dict(DEFAULTS)
    with conexion() as con:
        for fila in con.execute("SELECT clave, valor FROM ajustes"):
            out[fila["clave"]] = json.loads(fila["valor"])
    return out


def guardar_ajustes(cambios: dict[str, Any]) -> dict[str, Any]:
    with conexion() as con:
        for k, v in cambios.items():
            if k not in DEFAULTS:
                continue
            if isinstance(DEFAULTS[k], float):
                v = float(v)
            con.execute("INSERT INTO ajustes(clave, valor) VALUES(?, ?) "
                        "ON CONFLICT(clave) DO UPDATE SET valor = excluded.valor",
                        (k, json.dumps(v)))
    return ajustes()


# --------------------------------------------------------------------------- filamentos

CAMPOS_FILAMENTO = ("marca", "material", "color_nombre", "color_hex", "peso_inicial_g",
                    "peso_restante_g", "precio_kg", "densidad", "perfil_slicer", "bandeja",
                    "notas", "activo")


def filamentos(incluir_inactivos: bool = False) -> list[dict]:
    sql = "SELECT * FROM filamentos"
    if not incluir_inactivos:
        sql += " WHERE activo = 1"
    with conexion() as con:
        return [dict(f) for f in con.execute(sql + " ORDER BY material, marca, color_nombre")]


def filamento(fid: int) -> dict | None:
    with conexion() as con:
        fila = con.execute("SELECT * FROM filamentos WHERE id = ?", (fid,)).fetchone()
        return dict(fila) if fila else None


def crear_filamento(datos: dict) -> dict:
    valores = {k: datos[k] for k in CAMPOS_FILAMENTO if k in datos}
    valores.setdefault("peso_restante_g", valores.get("peso_inicial_g", 1000))
    cols = ", ".join([*valores, "creado"])
    marcas = ", ".join("?" for _ in range(len(valores) + 1))
    with conexion() as con:
        cur = con.execute(f"INSERT INTO filamentos ({cols}) VALUES ({marcas})",
                          (*valores.values(), _ahora()))
        fid = cur.lastrowid
    return filamento(fid)


def editar_filamento(fid: int, datos: dict) -> dict | None:
    valores = {k: datos[k] for k in CAMPOS_FILAMENTO if k in datos}
    if valores:
        sets = ", ".join(f"{k} = ?" for k in valores)
        with conexion() as con:
            con.execute(f"UPDATE filamentos SET {sets} WHERE id = ?", (*valores.values(), fid))
    return filamento(fid)


def borrar_filamento(fid: int) -> None:
    # Baja lógica: el historial sigue pudiendo referenciarlo.
    with conexion() as con:
        con.execute("UPDATE filamentos SET activo = 0 WHERE id = ?", (fid,))


def descontar(consumos: dict[int, float]) -> None:
    with conexion() as con:
        for fid, gramos in consumos.items():
            con.execute("UPDATE filamentos SET peso_restante_g = MAX(peso_restante_g - ?, 0) "
                        "WHERE id = ?", (gramos, fid))


# --------------------------------------------------------------------------- trabajos

def crear_trabajo(nombre: str, archivo: str, gcode: str, cantidad: int, analisis: dict,
                  asignacion: dict, presupuesto: dict, precio: float) -> dict:
    with conexion() as con:
        cur = con.execute(
            "INSERT INTO trabajos (creado, nombre, archivo, gcode, cantidad, analisis, asignacion,"
            " presupuesto, precio) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (_ahora(), nombre, archivo, gcode, cantidad, json.dumps(analisis),
             json.dumps(asignacion), json.dumps(presupuesto), precio))
        tid = cur.lastrowid
    return trabajo(tid)


def actualizar_trabajo(tid: int, **campos: Any) -> dict | None:
    for k in ("analisis", "asignacion", "presupuesto"):
        if k in campos:
            campos[k] = json.dumps(campos[k])
    if campos:
        sets = ", ".join(f"{k} = ?" for k in campos)
        with conexion() as con:
            con.execute(f"UPDATE trabajos SET {sets} WHERE id = ?", (*campos.values(), tid))
    return trabajo(tid)


def _trabajo_dict(fila: sqlite3.Row) -> dict:
    d = dict(fila)
    for k in ("analisis", "asignacion", "presupuesto"):
        d[k] = json.loads(d[k])
    return d


def trabajo(tid: int) -> dict | None:
    with conexion() as con:
        fila = con.execute("SELECT * FROM trabajos WHERE id = ?", (tid,)).fetchone()
        return _trabajo_dict(fila) if fila else None


def trabajos(limite: int = 100) -> list[dict]:
    with conexion() as con:
        return [_trabajo_dict(f) for f in
                con.execute("SELECT * FROM trabajos ORDER BY id DESC LIMIT ?", (limite,))]


def borrar_trabajo(tid: int) -> None:
    with conexion() as con:
        con.execute("DELETE FROM trabajos WHERE id = ?", (tid,))
