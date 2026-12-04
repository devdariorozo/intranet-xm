"""Rutas de autenticación: login, logout y cambio de tema."""
from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response
from sqlmodel import Session

from .. import logs, sesiones
from ..auth import authenticate, login_session, logout_session, get_current_user
from ..database import get_session
from ..models import User, Theme
from ..templating import render

router = APIRouter()


@router.get("/login")
def login_form(request: Request, motivo: str = "", user: User = Depends(get_current_user)):
    if user:
        return RedirectResponse("/", status_code=303)
    return render(request, "login.html", error=None, aviso=sesiones.MENSAJES.get(motivo))


@router.post("/login")
def login_submit(
    request: Request,
    email: str = Form(...),
    password: str = Form(...),
    session: Session = Depends(get_session),
):
    user, bloqueo = authenticate(session, email, password)
    if bloqueo:
        logs.warn("acceso.login", "AUTH-001", f"Intento sobre cuenta bloqueada: {email.strip()[:120]}")
        return render(request, "login.html",
                      error=f"Demasiados intentos fallidos. Intenta de nuevo en {bloqueo} "
                            f"minuto{'s' if bloqueo != 1 else ''}.")
    if not user:
        logs.warn("acceso.login", "AUTH-001", f"Credenciales incorrectas para {email.strip()[:120]}")
        return render(request, "login.html", error="Correo o contraseña incorrectos.")
    login_session(request, user, session)
    logs.info("acceso.login", "AUTH-005", f"Usuario {user.id} inició sesión")
    return RedirectResponse("/", status_code=303)


@router.get("/logout")
def logout(request: Request, session: Session = Depends(get_session)):
    logout_session(request, session)
    return RedirectResponse("/login", status_code=303)


@router.post("/sesion/pulso")
def sesion_pulso(request: Request, session: Session = Depends(get_session)):
    """Señal de una pestaña abierta (static/js/sesion.js). No cuenta como
    actividad del usuario. 401 = la sesión ya terminó: la pestaña va al login."""
    if not sesiones.validar(request, session, actividad=False):
        motivo = getattr(request.state, sesiones.CLAVE_MOTIVO, "")
        return JSONResponse({"ok": False, "login": "/login" + (f"?motivo={motivo}" if motivo else "")},
                            status_code=401)
    return JSONResponse({"ok": True, "pulso": sesiones.PULSO_SEGUNDOS})


@router.post("/sesion/cerrando")
def sesion_cerrando(request: Request, session: Session = Depends(get_session)):
    """Una pestaña se cerró o salió de la página (navigator.sendBeacon)."""
    sesiones.pestana_cerrada(request, session)
    return Response(status_code=204)


@router.post("/theme")
def set_theme(
    request: Request,
    theme: str = Form(...),
    user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    """Persiste el tema elegido (claro/oscuro/sistema) del usuario."""
    if user and theme in {t.value for t in Theme}:
        user.theme = Theme(theme)
        session.add(user)
        session.commit()
    return RedirectResponse(request.headers.get("referer", "/"), status_code=303)
