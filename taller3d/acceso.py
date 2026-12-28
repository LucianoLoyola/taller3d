"""Acceso desde internet (tu dominio por Cloudflare Tunnel + Cloudflare Access).

Cloudflare Access pide el login con Google antes de dejar pasar cualquier pedido al túnel.
Esto es la segunda capa: todo pedido que no sea local (desde esta PC, a 127.0.0.1/localhost)
tiene que traer el JWT firmado por Access (`Cf-Access-Jwt-Assertion`), con la audiencia (AUD)
de la aplicación y un mail permitido. Si falta la configuración, se rechaza (falla cerrado).

Red local: con `"lan": true` en config.json la app escucha en todas las interfaces y deja
pasar los pedidos que vienen de direcciones privadas (192.168.x.x, 10.x, etc.) sin Cloudflare.

Configuración:
  - `cloudflare/acceso.json`: {"dominio": "...", "equipo": "<team>.cloudflareaccess.com", "aud": "<AUD tag>"} (ver acceso.example.json)
  - `config.json` (privado): "acceso_emails": ["mail@permitido"]
"""
from __future__ import annotations

import asyncio
import ipaddress
import json
import logging
from functools import lru_cache

import jwt
from fastapi.responses import PlainTextResponse

from . import config

log = logging.getLogger("taller3d.acceso")
ACCESO_PATH = config.BASE / "cloudflare" / "acceso.json"
HOSTS_LOCALES = {"127.0.0.1", "localhost", "[::1]"}
# Cabeceras que agrega Cloudflare: si vienen, el pedido llegó por el túnel aunque cloudflared
# se conecte desde 127.0.0.1.
CABECERAS_CF = ("cf-connecting-ip", "cf-ray", "cf-access-jwt-assertion")


def _ajustes() -> dict:
    datos = json.loads(ACCESO_PATH.read_text(encoding="utf-8")) if ACCESO_PATH.exists() else {}
    datos["emails"] = [e.lower() for e in config.printer_config().get("acceso_emails", [])]
    return datos


@lru_cache(maxsize=1)
def _claves(equipo: str) -> jwt.PyJWKClient:
    return jwt.PyJWKClient(f"https://{equipo}/cdn-cgi/access/certs", cache_keys=True, lifespan=3600)


def _ip_privada(ip: str) -> bool:
    try:
        return ipaddress.ip_address(ip).is_private
    except ValueError:
        return False


def es_local(request) -> bool:
    if any(h in request.headers for h in CABECERAS_CF):
        return False
    host = (request.headers.get("host") or "").rsplit(":", 1)[0].lower()
    if host in HOSTS_LOCALES:
        return True
    cliente = request.client.host if request.client else ""
    return bool(config.printer_config().get("lan")) and _ip_privada(cliente)


def verificar(token: str) -> str:
    """Devuelve el mail del token si es válido; si no, lanza una excepción."""
    a = _ajustes()
    if not a.get("equipo") or not a.get("aud") or not a["emails"]:
        raise PermissionError("acceso remoto sin configurar")
    clave = _claves(a["equipo"]).get_signing_key_from_jwt(token)
    datos = jwt.decode(token, clave.key, algorithms=["RS256"], audience=a["aud"],
                       issuer=f"https://{a['equipo']}", options={"require": ["exp", "iat", "aud", "iss"]})
    email = (datos.get("email") or "").lower()
    if email not in a["emails"]:
        raise PermissionError(f"mail no permitido: {email or '(sin mail)'}")
    return email


async def middleware(request, call_next):
    if es_local(request):
        return await call_next(request)
    token = request.headers.get("cf-access-jwt-assertion") or request.cookies.get("CF_Authorization")
    if not token:
        log.warning("Acceso remoto sin token de Cloudflare Access: %s %s", request.method, request.url.path)
        return PlainTextResponse("No autorizado", status_code=403)
    try:
        await asyncio.to_thread(verificar, token)
    except Exception as e:  # noqa: BLE001 — cualquier falla de verificación = rechazo
        log.warning("Acceso remoto rechazado (%s): %s %s", e, request.method, request.url.path)
        return PlainTextResponse("No autorizado", status_code=403)
    return await call_next(request)
