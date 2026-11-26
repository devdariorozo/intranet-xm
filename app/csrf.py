"""Protección CSRF (falsificación de peticiones entre sitios).

- Cada sesión tiene un token secreto (`session["csrf"]`). Toda petición que
  cambia datos (POST, PUT, PATCH, DELETE) debe traerlo, en la cabecera
  `X-CSRF-Token` o en el campo de formulario `csrf_token`; si no coincide, 403.
- Si la petición trae `Origin` (o `Referer`) de otro sitio, también 403.
- El token lo agregan solos `static/js/app.js` (a todos los formularios y a
  `fetch`) y la plantilla de inicio de sesión. Las cookies además van con
  SameSite=Lax (capa adicional).

Middleware ASGI puro: lee el cuerpo una sola vez y se lo devuelve intacto a la
ruta (los formularios y archivos siguen funcionando igual).
"""
from __future__ import annotations

import hmac
import re
import secrets
from urllib.parse import parse_qs, urlparse

INSEGUROS = {"POST", "PUT", "PATCH", "DELETE"}
CAMPO = "csrf_token"
CABECERA = b"x-csrf-token"
_MULTIPART = re.compile(rb'name="csrf_token"\r\n\r\n([^\r\n]+)')


def token(session: dict) -> str:
    """Token de la sesión (lo crea si no existe)."""
    if "csrf" not in session:
        session["csrf"] = secrets.token_urlsafe(32)
    return session["csrf"]


class CSRFMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        session = scope.get("session")
        esperado = token(session) if session is not None else None
        if scope["method"] not in INSEGUROS:
            return await self.app(scope, receive, send)

        headers = {k.lower(): v for k, v in scope.get("headers", [])}
        # 1) Mismo sitio: Origin (o Referer) debe ser el host de la petición.
        host = headers.get(b"host", b"").decode("latin-1")
        origen = headers.get(b"origin", b"").decode("latin-1") or headers.get(b"referer", b"").decode("latin-1")
        if origen and origen != "null" and urlparse(origen).netloc != host:
            return await self._rechazar(scope, send, "origen distinto")

        # 2) Token: cabecera o campo del formulario (leyendo el cuerpo una vez).
        cuerpo, mensajes = b"", []
        recibido = headers.get(CABECERA, b"").decode("latin-1")
        if not recibido:
            while True:
                msg = await receive()
                mensajes.append(msg)
                cuerpo += msg.get("body", b"")
                if not msg.get("more_body"):
                    break
            tipo = headers.get(b"content-type", b"").decode("latin-1")
            if tipo.startswith("application/x-www-form-urlencoded"):
                recibido = (parse_qs(cuerpo.decode("utf-8", "replace")).get(CAMPO) or [""])[0]
            elif tipo.startswith("multipart/form-data"):
                m = _MULTIPART.search(cuerpo)
                recibido = m.group(1).decode("latin-1") if m else ""
        if not esperado or not recibido or not hmac.compare_digest(recibido, esperado):
            return await self._rechazar(scope, send, "token ausente o inválido")

        if mensajes:                            # devolver el cuerpo intacto a la ruta
            pendientes = list(mensajes)

            async def receive_replay():
                if pendientes:
                    return pendientes.pop(0)
                return await receive()
            return await self.app(scope, receive_replay, send)
        return await self.app(scope, receive, send)

    async def _rechazar(self, scope, send, motivo: str):
        from . import logs
        logs.warn("seguridad", "AUTH-006", f"Petición rechazada por CSRF ({motivo}): {scope['method']} {scope.get('path', '')}")
        cuerpo = ("La página expiró o la solicitud no es válida. Vuelve a cargar la página e inténtalo de nuevo.").encode("utf-8")
        await send({"type": "http.response.start", "status": 403,
                    "headers": [(b"content-type", b"text/plain; charset=utf-8"),
                                (b"content-length", str(len(cuerpo)).encode())]})
        await send({"type": "http.response.body", "body": cuerpo})
