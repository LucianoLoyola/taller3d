"""Servidor web de Taller 3D (FastAPI)."""
from __future__ import annotations

import asyncio
import contextlib
import logging
import shutil
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from pycentauri import mjpeg_broadcast
from pycentauri.server import PrinterManager

from . import acceso, config, consumo, db, presupuesto, seguridad, slicer, timelapse

log = logging.getLogger("taller3d")
STATIC = Path(__file__).parent / "static"

ESTADOS = {
    0: "En espera", 1: "Haciendo home", 5: "Pausando", 6: "En pausa", 7: "Deteniendo",
    8: "Detenida", 9: "Terminada", 10: "Verificando archivo", 11: "Verificando impresora",
    12: "Reanudando", 13: "Imprimiendo", 14: "Error", 15: "Nivelando cama",
    16: "Precalentando", 17: "Prueba de resonancia", 18: "Iniciando impresión",
    19: "Nivelación lista", 20: "Precalentado", 21: "Home listo", 22: "Resonancia lista",
    23: "Cargando filamento", 24: "Descargando filamento", 27: "Cambiando filamento",
    28: "Filamento cargado", 29: "Descargando filamento",
    99: "Ocupada (calibrando / tarea interna)",
}
LIBRE = (None, 0, 8, 9, 14)

app = FastAPI(title="Taller 3D", docs_url="/api/docs")
_manager: PrinterManager | None = None
_grabador: timelapse.Grabador | None = None
_lock_laminado = asyncio.Lock()


# --------------------------------------------------------------------------- ciclo de vida

@app.on_event("startup")
async def _inicio() -> None:
    global _manager, _grabador
    db.init()
    consumo.init()
    cfg = config.printer_config()
    if cfg.get("host"):
        _manager = PrinterManager(cfg["host"], enable_control=True,
                                  access_code=cfg.get("access_code"))
        asyncio.create_task(_manager.start())
        _grabador = timelapse.Grabador(_manager)
        asyncio.create_task(_grabador.correr(), name="timelapse")
        asyncio.create_task(consumo.Contador(_manager).correr(), name="consumo")
        log.info("Conectando a la impresora %s", cfg["host"])
    else:
        log.warning("config.json sin 'host': la app funciona sin impresora")


@app.on_event("shutdown")
async def _fin() -> None:
    if _manager:
        await _manager.stop()


def _printer():
    if _manager is None:
        raise HTTPException(503, "No hay impresora configurada (config.json)")
    return _manager.printer  # lanza 503 si no está conectada


# --------------------------------------------------------------------------- impresora

@app.get("/api/estado")
async def estado() -> dict[str, Any]:
    if _manager is None or not _manager._ready.is_set():
        return {"conectada": False}
    try:
        st = await asyncio.wait_for(_manager.printer.status(), 8)
    except Exception as e:  # noqa: BLE001
        return {"conectada": False, "error": str(e)}
    cc2 = st.raw.get("_cc2", {}) if isinstance(st.raw, dict) else {}
    pi = st.print_info
    codigo = st.print_status
    return {
        "conectada": True,
        "codigo": codigo,
        "estado": ESTADOS.get(codigo, f"Estado {codigo}") if codigo is not None else "En espera",
        "libre": codigo in LIBRE,
        "archivo": st.filename,
        "progreso": st.progress or 0,
        "capa": pi.current_layer if pi else None,
        "capas": pi.total_layer if pi else None,
        "restante_s": cc2.get("remaining_time_sec"),
        "boquilla": [st.temp_nozzle, st.temp_nozzle_target],
        "cama": [st.temp_bed, st.temp_bed_target],
        "camara": [st.temp_chamber, st.temp_chamber_target],
        "ventiladores": st.fan_speed,
        "luz": st.light,
        "velocidad_mm_s": round(cc2["gcode_move_speed"] / 60) if cc2.get("gcode_move_speed") else None,
        "secado": _secado_info(),
    }


# --------------------------------------------------------------------------- temperatura de la cama
# La CC2 apaga los calentadores tras unos minutos sin trabajo. Para secar filamento sobre la cama,
# "mantener" reenvía el objetivo periódicamente mientras la impresora esté libre y lo apaga al vencer.

CAMA_MAX = 100
_secado: dict[str, Any] = {}  # {"cama": °C, "hasta": datetime, "tarea": Task}


def _cama(p, grados: float):
    # El firmware de la CC2 rechaza decimales (60.0 -> error 1003; 60 -> ok), y pycentauri manda float.
    return p._cc2_request(1028, {"heater_bed": int(round(grados))})


def _secado_info() -> dict | None:
    if not _secado:
        return None
    return {"cama": _secado["cama"], "hasta": _secado["hasta"].isoformat(timespec="seconds")}


async def _mantener_cama(cama: float, hasta: datetime) -> None:
    try:
        while datetime.now() < hasta:
            try:
                st = await asyncio.wait_for(_manager.printer.status(), 8)
                if st.print_status not in LIBRE:
                    log.info("Secado cancelado: la impresora empezó un trabajo")
                    return  # no pisar las temperaturas de una impresión
                if not st.temp_bed_target or abs(st.temp_bed_target - cama) > 0.5:
                    await asyncio.wait_for(_cama(_manager.printer, cama), 15)
                    log.info("Secado: cama reenviada a %s °C", cama)
            except Exception as e:  # noqa: BLE001
                log.warning("Secado: no se pudo verificar/reenviar la cama: %s", e)
            await asyncio.sleep(30)
        with contextlib.suppress(Exception):
            await asyncio.wait_for(_cama(_manager.printer, 0), 15)
        log.info("Secado terminado: cama apagada")
    finally:
        if _secado.get("tarea") is asyncio.current_task():
            _secado.clear()


def _cancelar_secado() -> None:
    t = _secado.get("tarea")
    _secado.clear()
    if t and not t.done():
        t.cancel()


class Temperatura(BaseModel):
    cama: float
    horas: float | None = None  # si viene, mantiene la temperatura ese tiempo y después apaga


@app.post("/api/temperatura")
async def set_temperatura(t: Temperatura) -> dict:
    if not 0 <= t.cama <= CAMA_MAX:
        raise HTTPException(400, f"La cama va de 0 a {CAMA_MAX} °C")
    p = _printer()
    _cancelar_secado()
    try:
        await asyncio.wait_for(_cama(p, t.cama), 15)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(502, f"La impresora no respondió: {e}") from e
    if t.horas and t.cama > 0:
        if not 0 < t.horas <= 24:
            raise HTTPException(400, "El tiempo va de 0 a 24 horas")
        hasta = datetime.now() + timedelta(hours=t.horas)
        _secado.update(cama=t.cama, hasta=hasta)
        _secado["tarea"] = asyncio.create_task(_mantener_cama(t.cama, hasta), name="secado")
        log.info("Secado: cama a %s °C hasta %s", t.cama, hasta)
    return {"ok": True, "secado": _secado_info()}


@app.delete("/api/temperatura")
async def apagar_cama() -> dict:
    _cancelar_secado()
    try:
        await asyncio.wait_for(_cama(_printer(), 0), 15)
    except HTTPException:
        raise
    except Exception as e:  # noqa: BLE001
        raise HTTPException(502, f"La impresora no respondió: {e}") from e
    return {"ok": True}


@app.get("/api/canvas")
async def canvas() -> dict[str, Any]:
    try:
        cs = await asyncio.wait_for(_printer().canvas_status(), 8)
    except HTTPException:
        raise
    except Exception as e:  # noqa: BLE001
        raise HTTPException(502, f"No se pudo leer el Canvas: {e}") from e
    return {
        "auto_refill": cs.auto_refill,
        "bandeja_activa": cs.active_tray_id,
        "bandejas": [
            {"id": t.tray_id, "nombre": t.filament_name, "tipo": t.filament_type,
             "color": ("#" + t.filament_color.lstrip("#")) if t.filament_color else "",
             "marca": t.brand, "cargada": t.status == 1}
            for u in cs.canvas_list for t in u.tray_list
        ],
    }


@app.get("/stream")
async def stream() -> StreamingResponse:
    if _manager is None:
        raise HTTPException(503, "Sin impresora")
    try:
        media, chunks = await _manager.camera.subscribe()
    except mjpeg_broadcast.CameraUnavailable as e:
        raise HTTPException(502, f"Cámara no disponible: {e}") from e
    return StreamingResponse(chunks, media_type=media)


@app.get("/api/foto")
async def foto() -> Response:
    try:
        jpg = await asyncio.wait_for(_printer().snapshot(), 10)
    except HTTPException:
        raise
    except Exception as e:  # noqa: BLE001
        raise HTTPException(502, str(e)) from e
    return Response(jpg, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


@app.post("/api/impresora/{accion}")
async def accion(accion: str) -> dict[str, str]:
    p = _printer()
    acciones = {
        "pausar": p.pause, "reanudar": p.resume, "detener": p.stop,
        "luz_on": lambda: p.set_light(True), "luz_off": lambda: p.set_light(False),
    }
    if accion not in acciones:
        raise HTTPException(404, "Acción desconocida")
    try:
        await asyncio.wait_for(acciones[accion](), 15)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(502, f"La impresora no respondió: {e}") from e
    return {"ok": accion}


# --------------------------------------------------------------------------- historial de la impresora

RESULTADOS = {1: "Completada", 2: "Cancelada", 3: "Error", 0: "En curso"}


@app.get("/api/historial_impresora")
async def historial_impresora() -> list[dict]:
    """Impresiones registradas por la CC2 (incluye las lanzadas desde su pantalla),
    con el timelapse de Taller 3D asociado si lo hay."""
    try:
        h = await asyncio.wait_for(_printer().print_history(), 10)
    except HTTPException:
        raise
    except Exception as e:  # noqa: BLE001
        raise HTTPException(502, f"No se pudo leer el historial de la impresora: {e}") from e
    raw = getattr(h, "raw", h) or {}
    videos = await asyncio.to_thread(timelapse.listar)
    archivos = await _archivos_impresora()
    rollos = {r["id"]: r for r in await asyncio.to_thread(db.filamentos, True)}
    out = []
    for t in raw.get("history_task_list", []):
        ini, fin = t.get("begin_time") or 0, t.get("end_time") or 0
        nombre = t.get("task_name", "")
        video = next((v for v in videos if v.get("archivo") == nombre
                      and ini - 120 <= (v.get("inicio") or 0) <= (fin or ini) + 120), None)
        out.append({
            "id": t.get("task_id"), "archivo": nombre,
            "inicio": ini, "fin": fin, "duracion_s": max(0, fin - ini) if fin else None,
            "estado": t.get("task_status"),
            "resultado": RESULTADOS.get(t.get("task_status"), f"Estado {t.get('task_status')}"),
            "timelapse": video["id"] if video else None,
            "timelapse_impresora": bool(t.get("time_lapse_video_size")),
            **_consumo_de(t, archivos, rollos),
        })
    out.sort(key=lambda x: x["inicio"], reverse=True)
    return out


async def _archivos_impresora() -> dict[str, dict]:
    """Archivos de la CC2 → {nombre: {"gramos", "tiempo_s"}} (para estimar lo no registrado)."""
    p, out, offset = _printer(), {}, 0
    try:
        while True:
            r = await asyncio.wait_for(p.list_files("local", offset=offset, limit=100), 10)
            lista = r.get("file_list") or []
            for f in lista:
                out[f.get("filename")] = {"gramos": float(f.get("total_filament_used") or 0),
                                          "tiempo_s": float(f.get("print_time") or 0)}
            offset += len(lista)
            if not lista or offset >= (r.get("total") or 0):
                return out
    except Exception as e:  # noqa: BLE001
        log.debug("archivos de la impresora: %r", e)
        return out


def _consumo_de(t: dict, archivos: dict, rollos: dict) -> dict:
    """Lo que gastó una impresión del historial y si ya se descontó del inventario."""
    regs = consumo.de_tarea(t.get("task_id") or "")
    if regs:
        partes = [{"gramos": r["gramos"], "descontado": bool(r["descontado"]),
                   "rollo": _nombre_rollo(rollos.get(r["filamento_id"])), "nota": r["nota"]}
                  for r in regs]
        pend = any(not r["descontado"] for r in regs)
        return {"gramos": round(sum(r["gramos"] for r in regs), 1), "consumo": partes,
                "pendiente": pend, "gramos_sugeridos": round(sum(r["gramos"] for r in regs if not r["descontado"]), 1)}
    # Sin registro (anterior al descuento automático o la app no la vio)
    a = archivos.get(t.get("task_name", ""), {})
    ini, fin = t.get("begin_time") or 0, t.get("end_time") or 0
    g = a.get("gramos") or 0
    if t.get("task_status") != 1 and a.get("tiempo_s") and fin > ini:
        g *= min(1.0, (fin - ini) / a["tiempo_s"])
    return {"gramos": None, "consumo": [], "pendiente": t.get("task_status") in (1, 2, 3),
            "gramos_sugeridos": round(g, 1) if g else None}


def _nombre_rollo(r: dict | None) -> str:
    return f"{r['marca']} {r['color_nombre']}".strip() if r else ""


class Descuento(BaseModel):
    filamento_id: int
    gramos: float
    archivo: str = ""
    resultado: str = ""


@app.post("/api/consumos/{task_id}/descontar")
def descontar_consumo(task_id: str, d: Descuento) -> dict:
    if d.gramos <= 0 or d.gramos > 5000:
        raise HTTPException(400, "Gramos inválidos")
    if not db.filamento(d.filamento_id):
        raise HTTPException(404, "Rollo no encontrado")
    try:
        return consumo.descontar_a_mano(task_id, d.archivo, d.resultado or "manual",
                                        d.filamento_id, d.gramos)
    except ValueError as e:
        raise HTTPException(409, str(e)) from e


@app.get("/api/consumos")
def consumos() -> list[dict]:
    """Gramos descontados del inventario por cada impresión terminada o cancelada."""
    return consumo.listar()


# --------------------------------------------------------------------------- timelapse

@app.get("/api/timelapse")
def listar_timelapse() -> dict:
    return {"grabacion": _grabador.estado() if _grabador else {"grabando": False},
            "videos": timelapse.listar()}


@app.get("/api/timelapse/{sid}.mp4")
def video_timelapse(sid: str) -> FileResponse:
    ruta = timelapse.ruta_video(sid)
    if not ruta:
        raise HTTPException(404, "Timelapse no encontrado")
    return FileResponse(ruta, media_type="video/mp4", filename=ruta.name)


@app.delete("/api/timelapse/{sid}")
def borrar_timelapse(sid: str) -> dict:
    if not timelapse.borrar(sid):
        raise HTTPException(404, "Timelapse no encontrado")
    return {"ok": True}


# --------------------------------------------------------------------------- ajustes / perfiles

@app.get("/api/ajustes")
def get_ajustes() -> dict:
    return db.ajustes()


@app.put("/api/ajustes")
def put_ajustes(cambios: dict[str, Any]) -> dict:
    return db.guardar_ajustes(cambios)


@app.get("/api/perfiles")
def perfiles() -> list[str]:
    return slicer.perfiles_filamento()


# --------------------------------------------------------------------------- inventario

class Filamento(BaseModel):
    marca: str = ""
    material: str = "PLA"
    color_nombre: str = ""
    color_hex: str = "#cccccc"
    peso_inicial_g: float = 1000
    peso_restante_g: float | None = None
    precio_kg: float = 0
    densidad: float = 1.24
    perfil_slicer: str = "Elegoo PLA @ECC2"
    bandeja: int | None = None
    notas: str = ""


@app.get("/api/filamentos")
def listar_filamentos() -> list[dict]:
    return db.filamentos()


@app.post("/api/filamentos")
def crear_filamento(f: Filamento) -> dict:
    datos = f.model_dump()
    if datos["peso_restante_g"] is None:
        datos["peso_restante_g"] = datos["peso_inicial_g"]
    return db.crear_filamento(datos)


@app.put("/api/filamentos/{fid}")
def editar_filamento(fid: int, datos: dict[str, Any]) -> dict:
    fila = db.editar_filamento(fid, datos)
    if not fila:
        raise HTTPException(404, "Filamento no encontrado")
    return fila


@app.delete("/api/filamentos/{fid}")
def borrar_filamento(fid: int) -> dict:
    db.borrar_filamento(fid)
    return {"ok": True}


# --------------------------------------------------------------------------- presupuestos

def _asignacion_filas(asignacion: dict) -> dict[int, dict | None]:
    return {int(k): (db.filamento(int(v)) if v else None) for k, v in asignacion.items()}


def _recalcular(t: dict) -> dict:
    filas = _asignacion_filas(t["asignacion"])
    p = presupuesto.calcular(t["analisis"], filas, db.ajustes(), t["cantidad"])
    return db.actualizar_trabajo(t["id"], presupuesto=p, precio=p["precio"])


@app.post("/api/presupuestos")
async def crear_presupuesto(
    archivo: UploadFile = File(...),
    filamento_id: int | None = Form(None),
    capa: float | None = Form(None),
    relleno: int | None = Form(None),
    soportes: bool = Form(False),
    brim: bool = Form(False),
    orientar: bool = Form(True),
    cantidad: int = Form(1),
) -> dict:
    nombre_orig = Path(archivo.filename or "modelo").name
    sello = datetime.now().strftime("%Y%m%d_%H%M%S")
    destino = config.UPLOADS_DIR / f"{sello}_{nombre_orig}"
    with open(destino, "wb") as fh:
        shutil.copyfileobj(archivo.file, fh)

    fil = db.filamento(filamento_id) if filamento_id else None
    base = slicer.nombre_seguro(nombre_orig.split(".")[0])
    nombre_trabajo = f"{base}_{sello}"
    ext = destino.suffix.lower()

    async with _lock_laminado:
        try:
            if ext in slicer.EXT_GCODE:
                gcode = config.GCODE_DIR / f"{nombre_trabajo}.gcode"
                shutil.copy(destino, gcode)
            elif slicer.es_gcode_3mf(destino):
                gcode = await asyncio.to_thread(slicer.extraer_gcode_3mf, destino)
            elif ext in slicer.EXT_MODELO:
                gcode = await asyncio.to_thread(
                    slicer.laminar, destino,
                    filamento=fil["perfil_slicer"] if fil else "Elegoo PLA @ECC2",
                    capa=capa, relleno=relleno, soportes=soportes, brim=brim,
                    orientar=orientar, nombre=nombre_trabajo)
            else:
                raise HTTPException(400, f"Formato no soportado: {ext}")
            analisis = (await asyncio.to_thread(slicer.analizar_gcode, gcode)).to_dict()
        except slicer.SlicerError as e:
            raise HTTPException(422, str(e)) from e

    # Asignación inicial: el filamento elegido para el extrusor 0; para G-code
    # multicolor se intenta emparejar por bandeja del Canvas.
    asignacion: dict[str, int | None] = {}
    inventario = db.filamentos()
    for uso in analisis["filamentos"]:
        i = uso["indice"]
        elegido = None
        if i == 0 and fil:
            elegido = fil["id"]
        else:
            por_bandeja = [f for f in inventario if f["bandeja"] == i]
            if por_bandeja:
                elegido = por_bandeja[0]["id"]
            elif len(analisis["filamentos"]) == 1 and fil:
                elegido = fil["id"]
        asignacion[str(i)] = elegido

    filas = _asignacion_filas(asignacion)
    p = presupuesto.calcular(analisis, filas, db.ajustes(), cantidad)
    return db.crear_trabajo(nombre_orig, str(destino), str(gcode), cantidad, analisis,
                            asignacion, p, p["precio"])


class CambioTrabajo(BaseModel):
    asignacion: dict[str, int | None] | None = None
    cantidad: int | None = None


@app.put("/api/trabajos/{tid}")
def editar_trabajo(tid: int, cambio: CambioTrabajo) -> dict:
    t = db.trabajo(tid)
    if not t:
        raise HTTPException(404, "Trabajo no encontrado")
    if cambio.asignacion is not None:
        t["asignacion"].update(cambio.asignacion)
    if cambio.cantidad:
        t["cantidad"] = cambio.cantidad
    db.actualizar_trabajo(tid, asignacion=t["asignacion"], cantidad=t["cantidad"])
    return _recalcular(t)


@app.post("/api/trabajos/{tid}/recalcular")
def recalcular(tid: int) -> dict:
    t = db.trabajo(tid)
    if not t:
        raise HTTPException(404, "Trabajo no encontrado")
    return _recalcular(t)


@app.get("/api/trabajos")
def listar_trabajos() -> list[dict]:
    return db.trabajos()


@app.delete("/api/trabajos/{tid}")
def borrar_trabajo(tid: int) -> dict:
    db.borrar_trabajo(tid)
    return {"ok": True}


@app.get("/api/trabajos/{tid}/gcode")
def descargar_gcode(tid: int) -> FileResponse:
    t = db.trabajo(tid)
    if not t or not Path(t["gcode"]).exists():
        raise HTTPException(404, "G-code no encontrado")
    return FileResponse(t["gcode"], filename=Path(t["gcode"]).name)


class Envio(BaseModel):
    descontar_inventario: bool = True
    iniciar: bool = True


@app.post("/api/trabajos/{tid}/imprimir")
async def imprimir(tid: int, envio: Envio) -> dict:
    t = db.trabajo(tid)
    if not t:
        raise HTTPException(404, "Trabajo no encontrado")
    gcode = Path(t["gcode"])
    if not gcode.exists():
        raise HTTPException(404, "El G-code ya no existe; volvé a presupuestar el modelo")
    p = _printer()
    st = await asyncio.wait_for(p.status(), 8)
    if st.print_status not in LIBRE:
        raise HTTPException(409, f"La impresora está ocupada ({ESTADOS.get(st.print_status)})")
    hay, motivo = await seguridad.filamento_disponible(p)
    if not hay:
        raise HTTPException(409, f"No se puede imprimir: {motivo}. Cargá filamento desde la "
                                 "pantalla de la impresora.")

    remoto = slicer.nombre_seguro(gcode.stem) + ".gcode"
    try:
        nombre = await p.upload_file(gcode, remote_name=remoto)
        if envio.iniciar:
            await asyncio.wait_for(p.start_print(nombre), 20)
    except Exception as e:  # noqa: BLE001
        log.exception("Fallo al enviar el trabajo %s", tid)
        raise HTTPException(502, f"No se pudo enviar a la impresora: {e}") from e

    if envio.iniciar:
        # Vigía: si empieza a imprimir sin filamento en el cabezal, la detiene.
        async def _vigia() -> None:
            res = await seguridad.vigilar_carga(p, aviso=log.error)
            log.info("Trabajo %s: vigía de carga → %s", tid, res)
            if res == "detenida":
                db.actualizar_trabajo(tid, estado="detenido_sin_filamento")
        asyncio.create_task(_vigia())

    # El inventario se descuenta al terminar la impresión (consumo.Contador), con los gramos
    # reales y el rollo de la bandeja que se usó; no acá, porque puede no llegar a imprimirse.
    return db.actualizar_trabajo(tid, estado="enviado" if envio.iniciar else "subido",
                                 enviado=datetime.now().isoformat(timespec="seconds"),
                                 nombre_remoto=nombre)


# --------------------------------------------------------------------------- estáticos

@app.get("/")
def index() -> FileResponse:
    return FileResponse(STATIC / "index.html")


app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.middleware("http")
async def _sin_cache(request, call_next):
    # Que el navegador revalide la interfaz: si no, tras actualizar la app seguía usando el app.js
    # viejo y los botones nuevos no hacían nada.
    resp = await call_next(request)
    if request.url.path == "/" or request.url.path.startswith("/static/"):
        resp.headers["Cache-Control"] = "no-cache"
    return resp


# Registrado último = corre primero: nada remoto llega a la app sin el login de Cloudflare Access.
app.middleware("http")(acceso.middleware)


with contextlib.suppress(Exception):
    db.init()
