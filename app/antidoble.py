"""Blindaje contra envíos dobles (estándar de todo el sistema).

Si un usuario manda una acción (POST) mientras la misma acción suya anterior
sigue en proceso (por ejemplo, pulsar "Enviar" varias veces seguidas), la
segunda se rechaza: no se repite el trabajo ni se satura el servidor.

- Clave: usuario de la sesión + ruta. Distintos usuarios o distintas acciones
  no se bloquean entre sí.
- Formulario normal: vuelve a la página con el aviso. Petición fetch: 409.
- La pantalla además desactiva el botón al enviar (static/js/app.js); esto
  cubre a quien se salte la pantalla o haga doble clic muy rápido.
Middleware ASGI puro; el estado vive en el proceso (cada réplica protege las
peticiones que atiende).
"""
from __future__ import annotations

from urllib.parse import quote, urlparse

AVISO = "Tu solicitud anterior todavía se está procesando. Espera a que termine antes de repetirla."
_en_proceso: set = set()
# Señales automáticas de la pestaña (app/sesiones.py): no son acciones del usuario
# y varias pestañas las mandan a la vez; nunca se rechazan como "dobles".
EXENTAS = ("/sesion/pulso", "/sesion/cerrando")


class AntiDobleEnvioMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] != "POST" or scope.get("path") in EXENTAS:
            return await self.app(scope, receive, send)
        session = scope.get("session") or {}
        uid = session.get("user_id")
        if not uid:
            return await self.app(scope, receive, send)
        clave = (uid, scope.get("path", ""))
        if clave in _en_proceso:
            return await self._rechazar(scope, send)
        _en_proceso.add(clave)
        try:
            await self.app(scope, receive, send)
        finally:
            _en_proceso.discard(clave)

    async def _rechazar(self, scope, send):
        from . import logs
        logs.warn("seguridad", "AUTH-007", f"Envío doble rechazado: usuario {(scope.get('session') or {}).get('user_id')} "
                  f"repitió {scope.get('path', '')} mientras la anterior seguía en proceso")
        headers = {k.lower(): v for k, v in scope.get("headers", [])}
        es_fetch = b"x-csrf-token" in headers or b"application/json" in headers.get(b"accept", b"")
        if es_fetch:
            cuerpo = AVISO.encode("utf-8")
            await send({"type": "http.response.start", "status": 409,
                        "headers": [(b"content-type", b"text/plain; charset=utf-8"),
                                    (b"content-length", str(len(cuerpo)).encode())]})
            await send({"type": "http.response.body", "body": cuerpo})
            return
        # Formulario: volver a la misma página (solo rutas propias) con el aviso.
        ref = urlparse(headers.get(b"referer", b"").decode("latin-1"))
        destino = (ref.path or "/") if ref.path.startswith("/") else "/"
        destino += ("&" if "?" in destino else "?") + "err=" + quote(AVISO)
        await send({"type": "http.response.start", "status": 303,
                    "headers": [(b"location", destino.encode("latin-1")), (b"content-length", b"0")]})
        await send({"type": "http.response.body", "body": b""})
