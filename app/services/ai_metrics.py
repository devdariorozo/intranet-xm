"""Métricas de consumo de IA para el tablero Control → Consumo de IA.

Responsabilidad única: calcular indicadores a partir de `ai_usage`. No arma
HTML ni conoce la petición (eso es del router y la plantilla) y no guarda nada.
Lee todo con dos consultas (consumo y nombres de usuario): sin N+1.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta
from typing import Dict, List, Optional

from sqlmodel import Session, select

from .. import appsettings
from ..models import AIUsage, User, now
from . import ai

FEATURE_LABEL = {"chat": "Chat del asistente", "risk": "Mejorar riesgo", "calendar_ia": "Carga de eventos con IA"}


def _feature(f: Optional[str]) -> str:
    return FEATURE_LABEL.get(f or "chat", f or "chat")


def _usuarios(session: Session) -> Dict[int, dict]:
    return {u.id: {"nombre": (u.full_name or u.email) + (" (eliminado)" if u.deleted_at else ""),
                   "email": u.email, "rol": u.rol_id}
            for u in session.exec(select(User)).all()}


def _costo(tokens: int, precio: dict) -> dict:
    usd = tokens / 1_000_000 * precio["price_per_1m_usd"]
    return {"usd": usd, "cop": usd * precio["usd_to_cop"]}


def proveedor() -> dict:
    """Proveedor configurado (sin exponer la llave)."""
    cfg = ai.effective_config()
    return {"nombre": ai.provider_name(cfg), "modelo": cfg["model"],
            "embeddings": cfg["embedding_model"], "configurado": bool(cfg["api_key"])}


def resumen(session: Session, dias: int = 30, top: int = 10) -> dict:
    """KPIs del mes, tendencia diaria de `dias` días, top `top` de usuarios del
    mes, consumo por usuario, por sección y por modelo, y alertas de tope y de gasto."""
    precio = ai.pricing()
    limite = appsettings.get_int("ai_monthly_token_limit")
    alerta_cop = appsettings.get_float("ai_monthly_cost_alert_cop")
    ahora = now()
    hoy = ahora.date()
    inicio_mes = ahora.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    desde = hoy - timedelta(days=dias - 1)

    filas = session.exec(select(AIUsage.user_id, AIUsage.feature, AIUsage.model,
                                AIUsage.total_tokens, AIUsage.created_at)).all()
    usuarios = _usuarios(session)

    total = mes = hoy_tk = 0
    por_dia: Dict[date, int] = defaultdict(int)
    por_usuario_mes: Dict[Optional[int], int] = defaultdict(int)
    por_seccion_mes: Dict[str, int] = defaultdict(int)
    por_modelo_mes: Dict[str, int] = defaultdict(int)
    for uid, feature, modelo, tokens, creado in filas:
        total += tokens
        d = creado.date()
        if d >= desde:
            por_dia[d] += tokens
        if d == hoy:
            hoy_tk += tokens
        if creado >= inicio_mes:
            mes += tokens
            por_usuario_mes[uid] += tokens
            por_seccion_mes[_feature(feature)] += tokens
            por_modelo_mes[modelo or "—"] += tokens

    serie = []
    for i in range(dias):
        d = desde + timedelta(days=i)
        tk = por_dia.get(d, 0)
        c = _costo(tk, precio)
        serie.append({"fecha": d.isoformat(), "label": d.strftime("%d/%m"), "tokens": tk,
                      "usd": round(c["usd"], 6), "cop": round(c["cop"], 2)})

    ranking = []
    for uid, tokens in sorted(por_usuario_mes.items(), key=lambda kv: kv[1], reverse=True):
        info = usuarios.get(uid, {"nombre": "Sistema", "email": "", "rol": None})
        costo = _costo(tokens, precio)
        pct = (tokens / limite * 100) if limite > 0 else None                 # tope igual para todos
        ranking.append({"nombre": info["nombre"], "email": info["email"], "tokens": tokens,
                        "usd": costo["usd"], "cop": costo["cop"], "pct_tope": pct,
                        # Estado: sin IA (llegó al tope) > pasó la alerta (sigue con IA) > normal
                        "estado": ("sin_ia" if limite > 0 and tokens >= limite else
                                   "alerta" if alerta_cop > 0 and costo["cop"] >= alerta_cop else "normal")})

    def _orden(d: Dict[str, int]) -> List[dict]:
        return [{"nombre": k, "tokens": v, **_costo(v, precio)}
                for k, v in sorted(d.items(), key=lambda kv: kv[1], reverse=True)]

    return {
        "proveedor": proveedor(),
        "precio": precio,
        "limite": limite,
        "alerta_cop": alerta_cop,
        "kpi": {
            "tokens_mes": mes, "costo_mes": _costo(mes, precio),
            "tokens_hoy": hoy_tk, "tokens_total": total, "costo_total": _costo(total, precio),
            "usuarios_mes": len([u for u in por_usuario_mes if u is not None]),
            "sin_ia": sum(1 for r in ranking if r["estado"] == "sin_ia"),
            "sobre_alerta": sum(1 for r in ranking if r["estado"] == "alerta"),
        },
        "serie": serie,
        "top_usuarios": ranking[:top],
        "por_seccion": _orden(por_seccion_mes),
        "por_modelo": _orden(por_modelo_mes),
    }


def detalle(session: Session, usuario: str = "", desde: str = "", hasta: str = "",
            seccion: str = "", limite: int = 200) -> dict:
    """Registros de consumo filtrados (más recientes primero) y su total."""
    precio = ai.pricing()
    q = select(AIUsage).order_by(AIUsage.created_at.desc())
    if usuario.isdigit():
        q = q.where(AIUsage.user_id == int(usuario))
    if seccion:
        q = q.where(AIUsage.feature == seccion)
    try:
        if desde:
            q = q.where(AIUsage.created_at >= datetime.fromisoformat(desde))
        if hasta:
            q = q.where(AIUsage.created_at < datetime.fromisoformat(hasta) + timedelta(days=1))
    except ValueError:
        pass
    filas = session.exec(q).all()
    usuarios = _usuarios(session)
    total = sum(f.total_tokens for f in filas)
    return {
        "total": total, "registros": len(filas), "costo": _costo(total, precio),
        "filas": [{"fecha": f.created_at.strftime("%d/%m/%Y %H:%M"),
                   "usuario": usuarios.get(f.user_id, {"nombre": "Sistema"})["nombre"],
                   "seccion": _feature(f.feature), "modelo": f.model, "tokens": f.total_tokens,
                   **_costo(f.total_tokens, precio)} for f in filas[:limite]],
        "secciones": sorted({(f.feature or "chat") for f in filas} | set(FEATURE_LABEL)),
    }
