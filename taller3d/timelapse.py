"""Timelapse armado por Taller 3D a partir de la cámara de la impresora.

Mientras la CC2 imprime, toma una foto por capa (y una cada INTERVALO_MAX_S si una
capa tarda mucho) usando la conexión MJPEG compartida de la app (la cámara admite
muy pocas conexiones, así que nunca abre una propia). Al terminar arma un .mp4 con
el ffmpeg de imageio-ffmpeg y guarda un .json con los datos de la impresión.

Archivos: data/timelapse/<id>.mp4 + <id>.json ; las fotos temporales en <id>/.
"""
from __future__ import annotations

import asyncio
import json
import logging
import shutil
import subprocess
import time
from datetime import datetime
from pathlib import Path

from . import config

log = logging.getLogger("taller3d.timelapse")

DIR = config.DATA / "timelapse"
IMPRIMIENDO = 13
FIN = {8: "detenida", 9: "terminada", 14: "error"}
INTERVALO_MAX_S = 60      # foto extra si una capa tarda más que esto
SONDEO_S = 2.0
SEGUNDOS_VIDEO_MIN = 6    # los timelapse cortos se estiran a ~6 s
FPS_MAX = 30
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class _Camara:
    """Suscripción a la cámara compartida que guarda siempre el último JPEG completo."""

    def __init__(self, manager) -> None:
        self._manager = manager
        self.ultimo: bytes | None = None
        self._tarea: asyncio.Task | None = None

    def iniciar(self) -> None:
        if self._tarea is None or self._tarea.done():
            self._tarea = asyncio.create_task(self._leer(), name="timelapse-camara")

    async def detener(self) -> None:
        if self._tarea:
            self._tarea.cancel()
            try:
                await self._tarea
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
        self._tarea = None
        self.ultimo = None

    async def _leer(self) -> None:
        while True:
            try:
                _, chunks = await self._manager.camera.subscribe()
                buf = b""
                async for chunk in chunks:
                    buf += chunk
                    fin = buf.rfind(b"\xff\xd9")
                    if fin != -1:
                        ini = buf.rfind(b"\xff\xd8", 0, fin)
                        if ini != -1:
                            self.ultimo = buf[ini:fin + 2]
                        buf = buf[fin + 2:]
                    if len(buf) > 4_000_000:  # basura sin marcadores: descartar
                        buf = b""
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001
                log.warning("timelapse: cámara no disponible (%r); reintento", e)
            await asyncio.sleep(5)


class Grabador:
    def __init__(self, manager) -> None:
        self._manager = manager
        self._camara = _Camara(manager)
        self.sesion: dict | None = None
        self._ultima_capa = -1
        self._ultima_foto = 0.0

    # ------------------------------------------------------------- estado público
    def estado(self) -> dict:
        if not self.sesion:
            return {"grabando": False}
        return {"grabando": True, "archivo": self.sesion["archivo"], "fotos": self.sesion["fotos"]}

    # ------------------------------------------------------------- ciclo
    async def correr(self) -> None:
        DIR.mkdir(parents=True, exist_ok=True)
        while not self._manager._ready.is_set():
            await asyncio.sleep(SONDEO_S)
        # Si la app se reinició a mitad de una impresión, retomar sus fotos; el resto, armarlo.
        actual = None
        try:
            st = await asyncio.wait_for(self._manager.printer.status(), 8)
            if st.print_status == IMPRIMIENDO and st.filename:
                actual = st.filename
        except Exception:  # noqa: BLE001
            pass
        if actual:
            self._retomar(actual)
        await asyncio.to_thread(_armar_pendientes, self.sesion["id"] if self.sesion else None)
        while True:
            try:
                await self._paso()
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001
                log.debug("timelapse: %r", e)
            await asyncio.sleep(SONDEO_S)

    async def _paso(self) -> None:
        if not self._manager._ready.is_set():
            return
        st = await asyncio.wait_for(self._manager.printer.status(), 8)
        codigo = st.print_status
        capa = (st.print_info.current_layer or 0) if st.print_info else 0

        if self.sesion is None:
            if codigo == IMPRIMIENDO and st.filename:
                self._empezar(st.filename)
            else:
                return
        elif st.filename and st.filename != self.sesion["archivo"]:
            await self._terminar("interrumpida")  # cambió el trabajo sin pasar por un fin
            return

        if codigo in FIN or codigo in (None, 0):
            await self._terminar(FIN.get(codigo, "terminada"))
            return

        self._camara.iniciar()
        _mantener_despierta(True)
        if codigo != IMPRIMIENDO or capa < 1:
            return  # preparación, pausa o cambio de filamento: sin fotos
        if self.sesion.get("capas") is None and st.print_info and st.print_info.total_layer:
            self.sesion["capas"] = st.print_info.total_layer
        ahora = time.monotonic()
        if capa != self._ultima_capa or ahora - self._ultima_foto >= INTERVALO_MAX_S:
            if self._guardar_foto():
                self._ultima_capa, self._ultima_foto = capa, ahora

    def _retomar(self, archivo: str) -> None:
        base = _base(archivo)
        carpetas = sorted(c for c in DIR.glob(f"*_{base}") if c.is_dir()
                          and not (c / "sesion.json").exists() and not (DIR / f"{c.name}.mp4").exists())
        if not carpetas:
            return
        c = carpetas[-1]
        fotos = len(list(c.glob("*.jpg")))
        try:
            inicio = datetime.strptime(c.name[:15], "%Y%m%d_%H%M%S").timestamp()
        except ValueError:
            inicio = c.stat().st_mtime
        self.sesion = {"id": c.name, "archivo": archivo, "inicio": inicio, "fotos": fotos, "capas": None}
        self._ultima_capa, self._ultima_foto = -1, 0.0
        log.info("timelapse: retoma %s (%d fotos)", c.name, fotos)

    def _empezar(self, archivo: str) -> None:
        sello = datetime.now().strftime("%Y%m%d_%H%M%S")
        base = _base(archivo)
        sid = f"{sello}_{base}"
        (DIR / sid).mkdir(parents=True, exist_ok=True)
        self.sesion = {"id": sid, "archivo": archivo, "inicio": time.time(), "fotos": 0, "capas": None}
        self._ultima_capa, self._ultima_foto = -1, 0.0
        log.info("timelapse: empieza %s", sid)

    def _guardar_foto(self) -> bool:
        jpg = self._camara.ultimo
        if not jpg or not self.sesion:
            return False
        self.sesion["fotos"] += 1
        (DIR / self.sesion["id"] / f"{self.sesion['fotos']:05d}.jpg").write_bytes(jpg)
        return True

    async def _terminar(self, resultado: str) -> None:
        sesion, self.sesion = self.sesion, None
        _mantener_despierta(False)
        await self._camara.detener()
        if not sesion:
            return
        sesion.update(fin=time.time(), resultado=resultado)
        (DIR / sesion["id"] / "sesion.json").write_text(json.dumps(sesion), encoding="utf-8")
        log.info("timelapse: termina %s (%s, %d fotos)", sesion["id"], resultado, sesion["fotos"])
        await asyncio.to_thread(armar, sesion["id"])


def _mantener_despierta(si: bool) -> None:
    """Evita que Windows suspenda la PC mientras la CC2 imprime (sin esto se cortan el
    timelapse y el seguimiento del consumo). Vale para el hilo que lo llama: el del loop."""
    try:
        import ctypes
        ES_CONTINUOUS, ES_SYSTEM_REQUIRED = 0x80000000, 0x00000001
        ctypes.windll.kernel32.SetThreadExecutionState(
            ES_CONTINUOUS | (ES_SYSTEM_REQUIRED if si else 0))
    except Exception as e:  # noqa: BLE001
        log.debug("timelapse: no pude cambiar la suspensión: %r", e)


def _base(archivo: str) -> str:
    return "".join(c if c.isalnum() or c in "-_" else "_" for c in Path(archivo).stem)[:60]


# ----------------------------------------------------------------- video

def _ffmpeg() -> str:
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()


def armar(sid: str) -> Path | None:
    """Arma <sid>.mp4 con las fotos de la carpeta <sid>/ y borra las fotos."""
    carpeta = DIR / sid
    meta_path = carpeta / "sesion.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.exists() else {"id": sid}
    fotos = sorted(carpeta.glob("*.jpg"))
    if len(fotos) < 2:
        log.info("timelapse %s: %d foto(s), no se arma video", sid, len(fotos))
        shutil.rmtree(carpeta, ignore_errors=True)
        return None
    fps = max(4, min(FPS_MAX, round(len(fotos) / SEGUNDOS_VIDEO_MIN)))
    salida = DIR / f"{sid}.mp4"
    cmd = [_ffmpeg(), "-y", "-loglevel", "error", "-framerate", str(fps),
           "-i", str(carpeta / "%05d.jpg"),
           # repetir el último cuadro 1,5 s para ver la pieza terminada
           "-vf", "tpad=stop_mode=clone:stop_duration=1.5,scale=trunc(iw/2)*2:trunc(ih/2)*2",
           "-c:v", "libx264", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(salida)]
    r = subprocess.run(cmd, capture_output=True, text=True, creationflags=_NO_WINDOW, timeout=900)
    if r.returncode != 0 or not salida.exists():
        log.error("timelapse %s: ffmpeg falló: %s", sid, r.stderr[-500:])
        return None
    meta.update(fotos=len(fotos), fps=fps, video=salida.name,
                duracion_video_s=round(len(fotos) / fps + 1.5, 1))
    (DIR / f"{sid}.json").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
    shutil.rmtree(carpeta, ignore_errors=True)
    log.info("timelapse %s: video listo (%d fotos, %d fps)", sid, len(fotos), fps)
    return salida


def _armar_pendientes(excluir: str | None = None) -> None:
    """Al arrancar, arma los timelapse que quedaron a medias (salvo el que se retoma)."""
    for carpeta in DIR.glob("*/"):
        if carpeta.name == excluir:
            continue
        if carpeta.is_dir() and not (DIR / f"{carpeta.name}.mp4").exists():
            meta = carpeta / "sesion.json"
            if not meta.exists():
                meta.write_text(json.dumps({"id": carpeta.name, "resultado": "interrumpida"}),
                                encoding="utf-8")
            try:
                armar(carpeta.name)
            except Exception as e:  # noqa: BLE001
                log.error("timelapse %s: %r", carpeta.name, e)


def listar() -> list[dict]:
    out = []
    for j in sorted(DIR.glob("*.json"), reverse=True):
        try:
            meta = json.loads(j.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            continue
        if (DIR / f"{j.stem}.mp4").exists():
            meta["id"] = j.stem
            meta["mb"] = round((DIR / f"{j.stem}.mp4").stat().st_size / 1048576, 1)
            out.append(meta)
    return out


def ruta_video(sid: str) -> Path | None:
    if not sid or any(c in sid for c in "/\\:") or ".." in sid:
        return None
    p = DIR / f"{sid}.mp4"
    return p if p.exists() else None


def borrar(sid: str) -> bool:
    p = ruta_video(sid)
    if not p:
        return False
    p.unlink()
    (DIR / f"{sid}.json").unlink(missing_ok=True)
    return True
