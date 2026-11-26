"""Rutas de autenticación: login, logout y cambio de tema."""
from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import RedirectResponse
from sqlmodel import Session

from .. import logs
from ..auth import authenticate, login_session, logout_session, get_current_user
from ..database import get_session
from ..models import User, Theme
from ..templating import render

router = APIRouter()


@router.get("/login")
def login_form(request: Request, user: User = Depends(get_current_user)):
    if user:
        return RedirectResponse("/", status_code=303)
    return render(request, "login.html", error=None)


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
    login_session(request, user)
    logs.info("acceso.login", "AUTH-005", f"Usuario {user.id} inició sesión")
    return RedirectResponse("/", status_code=303)


@router.get("/logout")
def logout(request: Request):
    logout_session(request)
    return RedirectResponse("/login", status_code=303)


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
