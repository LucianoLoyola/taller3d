"""Descuento automático del inventario al terminar cada impresión.

Vale para todo lo que imprime la CC2 (desde la app, desde Claude o desde la pantalla):
 - Gramos: los que la impresora informa para ese archivo (`total_filament_used` de la lista
   de archivos, incluye la purga). Si se cancela, la parte proporcional al progreso.
 - Rollo: la bandeja del Canvas que estuvo activa durante la impresión → el rollo del
   inventario con esa bandeja o, si no hay, el único rollo activo del mismo color.
   Si no hay rollo que corresponda (ej. un filamento de prueba no inventariado), se
   registra sin descontar.
Cada impresión se registra una sola vez (tabla `consumos`, clave = task_id de la CC2).
"""
from __future__ import annotations

import asyncio
import logging
import time
from collections import Counter

from . import db

log = logging.getLogger("taller3d.consumo")

IMPRIMIENDO = 13
FIN = {9: 1.0, 8: None, 14: None}   # None = proporcional al progreso
SONDEO_S = 5.0
CANVAS_CADA_S = 20.0
REVISAR_HISTORIAL_S = 600.0       # ponerse al día con el historial de la CC2
HISTORIAL_DESDE = 1795878000      # 2026-11-28: lo anterior se cargó a mano

SCHEMA = """
CREATE TABLE IF NOT EXISTS consumos (
    task_id TEXT PRIMARY KEY,
    fecha TEXT NOT NULL,
    archivo TEXT NOT NULL,
    resultado TEXT NOT NULL,
    gramos REAL NOT NULL,
    bandeja INTEGER,
    filamento_id INTEGER,
    descontado INTEGER NOT NULL DEFAULT 0,
    nota TEXT NOT NULL DEFAULT ''
);
"""


def init() -> None:
    with db.conexion() as con:
        con.executescript(SCHEMA)


def registrado(task_id: str) -> bool:
    with db.conexion() as con:
        return con.execute("SELECT 1 FROM consumos WHERE task_id = ?", (task_id,)).fetchone() is not None


def registrar(task_id: str, archivo: str, resultado: str, gramos: float, bandeja: int | None,
              color: str = "", filamento_id: int | None = None, nota: str = "") -> dict:
    """Guarda el consumo y lo descuenta del rollo que corresponda (una sola vez por task_id)."""
    if registrado(task_id):
        return {"task_id": task_id, "repetido": True}
    if filamento_id is None:
        filamento_id = rollo_para(bandeja, color)
    if filamento_id is not None and gramos > 0:
        db.descontar({filamento_id: gramos})
    with db.conexion() as con:
        con.execute("INSERT INTO consumos (task_id, fecha, archivo, resultado, gramos, bandeja, "
                    "filamento_id, descontado, nota) VALUES (?,?,?,?,?,?,?,?,?)",
                    (task_id, db._ahora(), archivo, resultado, round(gramos, 2), bandeja,
                     filamento_id, int(filamento_id is not None), nota))
    log.info("consumo: %s %s %.1f g bandeja=%s → rollo %s", archivo, resultado, gramos,
             bandeja, filamento_id)
    return {"task_id": task_id, "gramos": gramos, "filamento_id": filamento_id}


def rollo_para(bandeja: int | None, color: str = "") -> int | None:
    rollos = db.filamentos()
    if bandeja is not None:
        por_bandeja = [r for r in rollos if r["bandeja"] == bandeja]
        if len(por_bandeja) == 1:
            return por_bandeja[0]["id"]
    # El color que guarda el Canvas casi nunca es idéntico al del inventario: el más parecido,
    # si está cerca y no hay empate.
    c = _rgb(color)
    if c is None:
        return None
    dist = sorted((sum((a - b) ** 2 for a, b in zip(c, rgb)) ** 0.5, r["id"])
                  for r in rollos if (rgb := _rgb(r["color_hex"])) is not None)
    if dist and dist[0][0] <= COLOR_TOLERANCIA and (len(dist) == 1 or dist[1][0] - dist[0][0] > 20):
        return dist[0][1]
    return None


COLOR_TOLERANCIA = 60   # distancia RGB


def _rgb(hexa: str) -> tuple[int, int, int] | None:
    h = (hexa or "").strip().lstrip("#")
    if len(h) != 6:
        return None
    try:
        return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    except ValueError:
        return None


def asignar(task_id: str, filamento_id: int) -> dict | None:
    """Asigna un consumo pendiente (sin rollo) a un rollo y lo descuenta."""
    with db.conexion() as con:
        r = con.execute("SELECT * FROM consumos WHERE task_id = ?", (task_id,)).fetchone()
        if not r or r["descontado"]:
            return None
        db.descontar({filamento_id: r["gramos"]})
        con.execute("UPDATE consumos SET filamento_id = ?, descontado = 1 WHERE task_id = ?",
                    (filamento_id, task_id))
    return {"task_id": task_id, "filamento_id": filamento_id, "gramos": r["gramos"]}


def de_tarea(task_id: str) -> list[dict]:
    """Registros de una impresión (multicolor: uno por bandeja, 'task_id#bandeja')."""
    with db.conexion() as con:
        filas = con.execute("SELECT * FROM consumos WHERE task_id = ? OR task_id LIKE ?",
                            (task_id, f"{task_id}#%")).fetchall()
    return [dict(f) for f in filas]


def descontar_a_mano(task_id: str, archivo: str, resultado: str, filamento_id: int,
                     gramos: float) -> dict:
    """Desde el historial: asigna un consumo pendiente (con los gramos que confirme el
    usuario) o registra uno nuevo si la impresión no quedó registrada."""
    with db.conexion() as con:
        r = con.execute("SELECT * FROM consumos WHERE task_id = ?", (task_id,)).fetchone()
        if r and r["descontado"]:
            raise ValueError("Esa impresión ya está descontada")
        if r:
            db.descontar({filamento_id: gramos})
            con.execute("UPDATE consumos SET filamento_id = ?, descontado = 1, gramos = ?, "
                        "nota = ? WHERE task_id = ?",
                        (filamento_id, round(gramos, 2),
                         (r["nota"] + " · " if r["nota"] else "") + "descontado a mano", task_id))
            return {"task_id": task_id, "filamento_id": filamento_id, "gramos": gramos}
    return registrar(task_id, archivo, resultado, gramos, None, filamento_id=filamento_id,
                     nota="descontado a mano desde el historial")


def listar(limite: int = 100) -> list[dict]:
    with db.conexion() as con:
        filas = con.execute("SELECT * FROM consumos ORDER BY fecha DESC LIMIT ?", (limite,)).fetchall()
    return [dict(f) for f in filas]


class Contador:
    """Sigue la impresión en curso y registra el consumo cuando termina."""

    def __init__(self, manager) -> None:
        self._manager = manager
        self._actual: dict | None = None
        self._ultimo_canvas = 0.0

    async def correr(self) -> None:
        await asyncio.to_thread(init)
        ultima_revision = 0.0
        while True:
            try:
                if (self._actual is None and self._manager._ready.is_set()
                        and time.monotonic() - ultima_revision >= REVISAR_HISTORIAL_S):
                    ultima_revision = time.monotonic()
                    await self._ponerse_al_dia()
                await self._paso()
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001
                log.debug("consumo: %r", e)
            await asyncio.sleep(SONDEO_S)

    async def _paso(self) -> None:
        if not self._manager._ready.is_set():
            return
        p = self._manager.printer
        st = await asyncio.wait_for(p.status(), 8)
        pi = st.print_info
        codigo = st.print_status
        task = (pi.task_id if pi else None) or None
        archivo = (pi.filename if pi else None) or st.filename

        if codigo == IMPRIMIENDO and task and archivo:
            if not self._actual or self._actual["task_id"] != task:
                if self._actual:
                    await self._cerrar(None)
                self._actual = {"task_id": task, "archivo": archivo, "progreso": 0,
                                "bandejas": Counter(), "colores": {}}
            a = self._actual
            if pi and pi.total_ticks:
                a["progreso"] = max(a["progreso"], (pi.current_ticks or 0) / pi.total_ticks)
            elif pi and pi.progress is not None:
                a["progreso"] = max(a["progreso"], pi.progress / 100)
            if time.monotonic() - self._ultimo_canvas >= CANVAS_CADA_S:
                self._ultimo_canvas = time.monotonic()
                cs = await asyncio.wait_for(p.canvas_status(), 8)
                if cs.active_tray_id is not None and cs.active_tray_id >= 0:
                    a["bandejas"][cs.active_tray_id] += 1
                    for u in cs.canvas_list:
                        for t in u.tray_list:
                            if t.tray_id == cs.active_tray_id:
                                a["colores"][t.tray_id] = t.filament_color or ""
            return

        if self._actual and (codigo in FIN or codigo in (0, None)):
            await self._cerrar(codigo)

    async def _cerrar(self, codigo: int | None) -> None:
        a, self._actual = self._actual, None
        if not a or registrado(a["task_id"]):
            return
        total = await self._gramos_archivo(a["archivo"])
        if total is None:
            log.warning("consumo: no sé cuánto usa %s; no se descuenta", a["archivo"])
            await asyncio.to_thread(registrar, a["task_id"], a["archivo"], "sin datos", 0.0, None,
                                    nota="la impresora no informó gramos")
            return
        # La CC2 a veces pasa directo a "en espera" sin mostrar "terminada", y si se cortó el
        # MQTT el progreso queda congelado: el historial de la impresora tiene la última palabra.
        if codigo == 9 or a["progreso"] >= 0.99 or await self._completada_segun_historial(a["task_id"]):
            frac, resultado = 1.0, "completada"
        else:
            frac, resultado = min(1.0, a["progreso"]), "cancelada" if codigo == 8 else "interrumpida"
        if not a["bandejas"]:
            await asyncio.to_thread(registrar, a["task_id"], a["archivo"], resultado, total * frac,
                                    None, nota="no se vio la bandeja activa")
            return
        # Multicolor: reparto según el tiempo que estuvo activa cada bandeja (aproximado).
        n = sum(a["bandejas"].values())
        for i, (bandeja, veces) in enumerate(a["bandejas"].most_common()):
            tid = a["task_id"] if i == 0 else f"{a['task_id']}#{bandeja}"
            await asyncio.to_thread(registrar, tid, a["archivo"], resultado, total * frac * veces / n,
                                    bandeja, a["colores"].get(bandeja, ""))

    async def _ponerse_al_dia(self) -> None:
        """Registra lo que la CC2 imprimió mientras la app/PC estaba apagada (no vimos la
        bandeja: se descuenta solo si hay un único rollo activo; si no, queda pendiente)."""
        h = await asyncio.wait_for(self._manager.printer.print_history(), 10)
        h = getattr(h, "raw", h) or {}
        for t in h.get("history_task_list") or []:
            tid, archivo = t.get("task_id"), t.get("task_name") or ""
            estado, ini = t.get("task_status"), t.get("begin_time") or 0
            if not tid or estado not in (1, 2, 3) or ini < HISTORIAL_DESDE or registrado(tid):
                continue
            total = await self._gramos_archivo(archivo)
            if total is None:
                continue
            if estado == 1:
                gramos, resultado = total, "completada"
            else:   # sin progreso conocido: proporcional al tiempo estimado del archivo
                dur = max(0, (t.get("end_time") or ini) - ini)
                est = await self._tiempo_archivo(archivo) or dur or 1
                gramos, resultado = total * min(1.0, dur / est), "cancelada"
            rollos = db.filamentos()
            fid = rollos[0]["id"] if len(rollos) == 1 else None
            await asyncio.to_thread(registrar, tid, archivo, resultado, gramos, None, "",
                                    fid, "app apagada durante la impresión: falta asignar el rollo"
                                    if fid is None else "app apagada; único rollo activo")

    async def _completada_segun_historial(self, task_id: str) -> bool:
        for _ in range(3):   # el historial puede tardar unos segundos en actualizarse
            try:
                h = await asyncio.wait_for(self._manager.printer.print_history(), 10)
                h = getattr(h, "raw", h) or {}
                for t in h.get("history_task_list") or []:
                    if t.get("task_id") == task_id and t.get("task_status") in (1, 2, 3):
                        return t.get("task_status") == 1
            except Exception as e:  # noqa: BLE001
                log.debug("consumo: historial %r", e)
            await asyncio.sleep(5)
        return False

    async def _tiempo_archivo(self, archivo: str) -> float | None:
        r = await asyncio.wait_for(self._manager.printer.list_files("local", offset=0, limit=100), 10)
        for f in r.get("file_list") or []:
            if f.get("filename") == archivo:
                return float(f.get("print_time") or 0) or None
        return None

    async def _gramos_archivo(self, archivo: str) -> float | None:
        p = self._manager.printer
        offset = 0
        while True:
            r = await asyncio.wait_for(p.list_files("local", offset=offset, limit=100), 10)
            lista = r.get("file_list") or []
            for f in lista:
                if f.get("filename") == archivo:
                    return float(f.get("total_filament_used") or 0) or None
            offset += len(lista)
            if not lista or offset >= (r.get("total") or 0):
                return None
