"""Perfil de usuario (auto-gestión) y centro de notificaciones."""
from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from fastapi.responses import RedirectResponse
from sqlmodel import Session, select

from ..auth import permiso, require_user, verify_password, hash_password, validate_password
from ..database import get_session
from ..models import User, OperativeRole, Theme, Notification
from ..services.uploads import save_image, delete_image
from ..services.notifications import list_for
from ..templating import render

router = APIRouter()


# --------------------------------------------------------------------------- #
# Perfil
# --------------------------------------------------------------------------- #
@router.get("/perfil")
def profile(request: Request, user: User = Depends(require_user)):
    return render(request, "profile.html", user=user, oroles=list(OperativeRole))


@router.post("/perfil")
def profile_update(full_name: str = Form(""),
                   user: User = Depends(require_user), session: Session = Depends(get_session)):
    """El usuario solo cambia su nombre. El rol operativo lo asigna quien
    administra usuarios (Administración → Usuarios), no el propio usuario."""
    user.full_name = full_name.strip()
    session.add(user)
    session.commit()
    return RedirectResponse("/perfil?ok=Perfil actualizado", status_code=303)


@router.post("/perfil/avatar")
async def profile_avatar(image: UploadFile = File(None), remove: str = Form(""),
                         user: User = Depends(require_user), session: Session = Depends(get_session)):
    new_img = save_image(image)
    if new_img:
        delete_image(user.avatar_path)
        user.avatar_path = new_img
        msg = "Foto de perfil actualizada"
    elif remove:
        delete_image(user.avatar_path)
        user.avatar_path = ""
        msg = "Foto de perfil eliminada"
    else:
        return RedirectResponse("/perfil?err=Selecciona una imagen válida (máx 5MB)", status_code=303)
    session.add(user)
    session.commit()
    return RedirectResponse(f"/perfil?ok={msg}", status_code=303)


@router.post("/perfil/password")
def profile_password(current: str = Form(...), new: str = Form(...), confirm: str = Form(...),
                     user: User = Depends(require_user), session: Session = Depends(get_session)):
    if not verify_password(current, user.password_hash):
        return RedirectResponse("/perfil?err=La contraseña actual es incorrecta", status_code=303)
    err = validate_password(new)
    if err:
        return RedirectResponse(f"/perfil?err={err}", status_code=303)
    if new != confirm:
        return RedirectResponse("/perfil?err=Las contraseñas no coinciden", status_code=303)
    user.password_hash = hash_password(new)
    session.add(user)
    session.commit()
    return RedirectResponse("/perfil?ok=Contraseña actualizada", status_code=303)


# --------------------------------------------------------------------------- #
# Notificaciones
# --------------------------------------------------------------------------- #
@router.get("/notificaciones")
def notifications(request: Request, user: User = Depends(permiso("notificaciones", "ver")),
                  session: Session = Depends(get_session)):
    items = list_for(session, user.id)
    return render(request, "notifications.html", user=user, items=items)


@router.post("/notificaciones/leer-todo")
def notifications_read_all(user: User = Depends(permiso("notificaciones", "ver")), session: Session = Depends(get_session)):
    for n in session.exec(select(Notification).where(
        Notification.user_id == user.id, Notification.is_read == False)).all():  # noqa: E712
        n.is_read = True
        session.add(n)
    session.commit()
    return RedirectResponse("/notificaciones", status_code=303)


@router.post("/notificaciones/{nid}/leer")
def notification_read(nid: int, user: User = Depends(permiso("notificaciones", "ver")),
                      session: Session = Depends(get_session)):
    n = session.get(Notification, nid)
    if n and n.user_id == user.id:
        n.is_read = True
        session.add(n)
        session.commit()
    return RedirectResponse((n.link if n and n.link else "/notificaciones"), status_code=303)
