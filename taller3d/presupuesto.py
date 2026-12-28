"""Cálculo de costo y precio de venta de una impresión."""
from __future__ import annotations

import math
from typing import Any

from .slicer import DIAMETRO_MM


def _gramos(mm: float, densidad: float) -> float:
    return mm * math.pi * (DIAMETRO_MM / 2) ** 2 / 1000 * densidad


def calcular(analisis: dict, asignacion: dict[int, dict | None], ajustes: dict[str, Any],
             cantidad: int = 1) -> dict:
    """Devuelve el desglose de costos para `cantidad` piezas.

    analisis:   AnalisisGcode.to_dict()
    asignacion: {indice_extrusor: fila de filamento del inventario (o None)}
    """
    cantidad = max(int(cantidad or 1), 1)
    horas = analisis["tiempo_s"] / 3600

    materiales = []
    costo_material = 0.0
    gramos_total = 0.0
    purga_extra = float(ajustes["purga_extra_g"])
    for i, uso in enumerate(analisis["filamentos"]):
        fil = asignacion.get(uso["indice"])
        densidad = float(fil["densidad"]) if fil else float(ajustes["densidad_default"])
        precio_kg = float(fil["precio_kg"]) if fil else 0.0
        g_modelo = _gramos(uso["modelo_mm"], densidad)
        g_purga = _gramos(uso["purga_mm"], densidad) + (purga_extra if i == 0 else 0.0)
        g = g_modelo + g_purga
        costo = g / 1000 * precio_kg
        gramos_total += g
        costo_material += costo
        materiales.append({
            "indice": uso["indice"],
            "filamento_id": fil["id"] if fil else None,
            "filamento": (f"{fil['marca']} {fil['material']} {fil['color_nombre']}".strip()
                          if fil else f"{uso.get('tipo') or 'Filamento'} (sin asignar)"),
            "color_hex": (fil["color_hex"] if fil else uso.get("color") or "#888888"),
            "gramos_modelo": round(g_modelo, 2),
            "gramos_purga": round(g_purga, 2),
            "gramos": round(g, 2),
            "precio_kg": precio_kg,
            "costo": round(costo, 2),
            "restante_g": fil["peso_restante_g"] if fil else None,
            "alcanza": (fil["peso_restante_g"] >= g * cantidad) if fil else None,
        })

    energia = horas * float(ajustes["consumo_w"]) / 1000 * float(ajustes["precio_kwh"])
    amortizacion = horas * (float(ajustes["precio_impresora"]) / max(float(ajustes["vida_util_h"]), 1))
    mantenimiento = horas * float(ajustes["mantenimiento_h"])
    mano_obra = float(ajustes["minutos_preparacion"]) / 60 * float(ajustes["mano_obra_h"])

    por_pieza = costo_material + energia + amortizacion + mantenimiento
    falla = por_pieza * float(ajustes["factor_falla_pct"]) / 100
    costo_total = (por_pieza + falla) * cantidad + mano_obra + float(ajustes["extras_fijos"])
    precio = costo_total * (1 + float(ajustes["margen_pct"]) / 100)
    redondeo = float(ajustes["redondeo"]) or 0
    precio_final = math.ceil(precio / redondeo) * redondeo if redondeo > 0 else precio

    return {
        "moneda": ajustes["moneda"],
        "cantidad": cantidad,
        "horas_por_pieza": round(horas, 3),
        "horas_total": round(horas * cantidad, 2),
        "gramos_por_pieza": round(gramos_total, 2),
        "gramos_total": round(gramos_total * cantidad, 1),
        "materiales": materiales,
        "lineas": [
            {"concepto": "Material (incluye purga)", "monto": round(costo_material * cantidad, 2)},
            {"concepto": "Electricidad", "monto": round(energia * cantidad, 2)},
            {"concepto": "Amortización de la impresora", "monto": round(amortizacion * cantidad, 2)},
            {"concepto": "Mantenimiento", "monto": round(mantenimiento * cantidad, 2)},
            {"concepto": f"Margen por fallas ({ajustes['factor_falla_pct']:g}%)",
             "monto": round(falla * cantidad, 2)},
            {"concepto": "Mano de obra / preparación", "monto": round(mano_obra, 2)},
            {"concepto": "Extras fijos", "monto": round(float(ajustes["extras_fijos"]), 2)},
        ],
        "costo_total": round(costo_total, 2),
        "margen_pct": float(ajustes["margen_pct"]),
        "ganancia": round(precio_final - costo_total, 2),
        "precio": round(precio_final, 2),
        "precio_unitario": round(precio_final / cantidad, 2),
        "sin_precio": [m["filamento"] for m in materiales if not m["precio_kg"]],
    }
