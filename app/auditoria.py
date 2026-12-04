"""Auditoría de la configuración (tabla tbl_auditoria_config).

Cada cambio de una clave de `settings` queda con: clave, valor anterior, valor
nuevo, quién, cuándo y origen:
- "pantalla": desde Administración (routers/admin.py → _set_setting);
- "base de datos": cambio hecho con SQL directo, detectado por la
  sincronización en caliente (appsettings.sync, cada 30 s);
- "sistema": la app (ej. la secret_key generada al primer arranque).

Los secretos NUNCA se guardan: se registra "•••• (cambió)" o "(vacío)".
"""
from __future__ import annotations

from datetime import timedelta
from typing import Optional

from sqlmodel import Session, select

SECRETAS = {"smtp_password", "ai_api_key", "secret_key", "superadmin_password", "calendario_publico_clave"}


def _mostrar(clave: str, valor: Optional[str]) -> Optional[str]:
    if valor is None:
        return None
    if clave in SECRETAS:
        return "(vacío)" if not valor else "•••• (valor oculto)"
    return valor


def registrar(session: Session, clave: str, anterior: Optional[str], nuevo: Optional[str],
              usuario_id: Optional[int], origen: str) -> bool:
    """Agrega el registro si el valor realmente cambió (no hace commit)."""
    from .models import AuditoriaConfig, now
    if (anterior or "") == (nuevo or ""):
        return False
    session.add(AuditoriaConfig(aud_clave=clave, aud_anterior=_mostrar(clave, anterior),
                                aud_nuevo=_mostrar(clave, nuevo), aud_usuario_id=usuario_id,
                                aud_origen=origen, aud_fecha=now()))
    return True


def registrar_externos(session: Session, antes: dict, despues: dict) -> int:
    """Cambios detectados por la sincronización (SQL directo u otra instancia).
    Si ya hay un registro reciente de esa clave con ese mismo valor (otra
    réplica lo guardó desde la pantalla), no se duplica."""
    from .models import AuditoriaConfig, now
    n = 0
    hace = now() - timedelta(minutes=10)
    for clave in sorted(set(antes) | set(despues)):
        a, d = antes.get(clave), despues.get(clave)
        if (a or "") == (d or ""):
            continue
        ya = session.exec(select(AuditoriaConfig.aud_id).where(
            AuditoriaConfig.aud_clave == clave, AuditoriaConfig.aud_nuevo == _mostrar(clave, d),
            AuditoriaConfig.aud_fecha >= hace)).first()
        if ya:
            continue
        n += registrar(session, clave, a, d, None, "base de datos")
    return n


def historial(session: Session, limite: int = 100) -> list:
    """Últimos cambios, del más reciente al más antiguo, con el nombre de quién."""
    from .models import AuditoriaConfig, User
    filas = session.exec(select(AuditoriaConfig).order_by(AuditoriaConfig.aud_fecha.desc(),
                                                          AuditoriaConfig.aud_id.desc()).limit(limite)).all()
    nombres = {u.id: (u.full_name or u.email) for u in session.exec(select(User)).all()}
    return [{"fecha": f.aud_fecha, "clave": f.aud_clave, "anterior": f.aud_anterior, "nuevo": f.aud_nuevo,
             "quien": nombres.get(f.aud_usuario_id, "—") if f.aud_usuario_id else
             ("Base de datos" if f.aud_origen == "base de datos" else "Sistema"),
             "origen": f.aud_origen} for f in filas]
