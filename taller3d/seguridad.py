"""Controles de seguridad alrededor de una impresión en la CC2.

La CC2 devuelve el filamento al Canvas al terminar cada trabajo y lo vuelve a
cargar al empezar (M6211 A1 ...). Por eso, entre impresiones, el sensor del
cabezal marca 0 y eso es normal. Lo que NO es normal es que la impresora pase a
"Imprimiendo" sin filamento en el cabezal: en ese caso recorre la pieza en vacío
y la boquilla roza la placa (pasó en la primera impresión, 2026-11-26).
"""
from __future__ import annotations

import asyncio
import logging
import time

log = logging.getLogger("taller3d.seguridad")

IMPRIMIENDO = 13
TERMINALES = (8, 9, 14)


def _sensor_cabezal(st) -> int | None:
    cc2 = st.raw.get("_cc2", {}) if isinstance(st.raw, dict) else {}
    return cc2.get("filament_detected")


async def filamento_disponible(printer) -> tuple[bool, str]:
    """¿Hay filamento en el cabezal o en alguna bandeja del Canvas?"""
    st = await printer.status()
    if _sensor_cabezal(st) == 1:
        return True, "filamento en el cabezal"
    try:
        cs = await printer.canvas_status()
        cargadas = [t.tray_id + 1 for u in cs.canvas_list for t in u.tray_list if t.status == 1]
    except Exception:  # noqa: BLE001
        cargadas = []
    if cargadas:
        return True, f"Canvas con filamento en bandeja(s) {cargadas}"
    return False, "no hay filamento ni en el cabezal ni en el Canvas"


async def vigilar_carga(printer, *, limite_s: float = 600, intervalo_s: float = 2.0,
                        gracia_s: float = 4.0, aviso=print) -> str:
    """Tras iniciar una impresión, espera a que empiece a imprimir y confirma
    que el filamento llegó al cabezal. Si imprime sin filamento, la detiene.

    Devuelve "ok", "detenida" (sin filamento), "terminada" o "tiempo".
    """
    inicio = time.monotonic()
    imprimiendo_desde = None
    while time.monotonic() - inicio < limite_s:
        try:
            st = await printer.status()
        except Exception as e:  # noqa: BLE001
            log.warning("vigía: no se pudo leer el estado: %r", e)
            await asyncio.sleep(intervalo_s)
            continue
        codigo, sensor = st.print_status, _sensor_cabezal(st)
        capa = (st.print_info.current_layer or 0) if st.print_info else 0
        if codigo in TERMINALES:
            return "terminada"
        # El firmware ya informa "imprimiendo" durante la preparación (calentado,
        # carga desde el Canvas), cuando el sensor todavía marca 0. Recién se evalúa
        # al empezar la capa 1 (en la 1ª impresión fallida, la capa 1 arrancó sin filamento).
        if codigo == IMPRIMIENDO and capa >= 1:
            if sensor == 1:
                return "ok"
            imprimiendo_desde = imprimiendo_desde or time.monotonic()
            if time.monotonic() - imprimiendo_desde >= gracia_s:
                aviso("¡Imprimiendo sin filamento en el cabezal! Deteniendo la impresión.")
                log.error("vigía: imprimiendo sin filamento; se detiene la impresión")
                await printer.stop()
                return "detenida"
        await asyncio.sleep(intervalo_s)
    return "tiempo"
