"""Notificaciones in-app: creación y consulta."""
from typing import List

from sqlmodel import Session, select

from ..models import Notification, User, Role


def notify(session: Session, user_id: int, title: str, body: str = "", link: str = "") -> None:
    session.add(Notification(user_id=user_id, title=title, body=body, link=link))
    session.commit()


def notify_all(session: Session, title: str, body: str = "", link: str = "",
               only_active: bool = True) -> int:
    """Crea una notificación para todos los usuarios. Devuelve cuántas creó."""
    stmt = select(User)
    if only_active:
        stmt = stmt.where(User.is_active == True)  # noqa: E712
    users = session.exec(stmt).all()
    for u in users:
        session.add(Notification(user_id=u.id, title=title, body=body, link=link))
    session.commit()
    return len(users)


def unread_count(session: Session, user_id: int) -> int:
    return len(session.exec(
        select(Notification).where(Notification.user_id == user_id,
                                   Notification.is_read == False)  # noqa: E712
    ).all())


def list_for(session: Session, user_id: int, limit: int = 30) -> List[Notification]:
    return session.exec(
        select(Notification).where(Notification.user_id == user_id)
        .order_by(Notification.created_at.desc())
    ).all()[:limit]
