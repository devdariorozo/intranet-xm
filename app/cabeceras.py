"""Cabeceras de seguridad HTTP en TODAS las respuestas (incluidas 3xx/4xx/5xx y
archivos estáticos).

- Strict-Transport-Security (HSTS): el navegador solo usa HTTPS con el sitio
  durante 1 año. Sin includeSubDomains (no se impone a otros subdominios).
  Por HTTP el navegador la ignora, así que en local no afecta.
- X-Content-Type-Options, X-Frame-Options / frame-ancestors, Referrer-Policy y
  Permissions-Policy: endurecimiento básico (sin MIME sniffing, sin iframes de
  otros sitios, sin filtrar la URL completa a terceros, sin cámara/micrófono/GPS).

Middleware ASGI puro: se registra el más externo para cubrir también los errores.
Si una ruta ya fija una de estas cabeceras, se respeta la suya.
"""
from __future__ import annotations

CABECERAS: dict[bytes, bytes] = {
    b"strict-transport-security": b"max-age=31536000",
    b"x-content-type-options": b"nosniff",
    b"x-frame-options": b"DENY",
    b"content-security-policy": b"frame-ancestors 'none'",
    b"referrer-policy": b"strict-origin-when-cross-origin",
    b"permissions-policy": b"camera=(), microphone=(), geolocation=()",
}


class CabecerasSeguridadMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        async def enviar(message):
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                presentes = {k.lower() for k, _ in headers}
                headers += [(k, v) for k, v in CABECERAS.items() if k not in presentes]
                message["headers"] = headers
            await send(message)

        await self.app(scope, receive, enviar)
